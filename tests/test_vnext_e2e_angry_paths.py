"""End-to-end vNext MCP angry-path tests for high-risk student failure and recovery journeys.

Covers four real-student failure & recovery journeys through the live 8-tool vNext
MCP dispatchers (``dispatch_writer_tool`` and ``dispatch_reviewer_tool``) using real
selectable-text PDFs on disk, real SQLite ``sequence.db``, and zero mocks of core
gates or the Word compiler:

1. Messy Word writing sheet edited in the Mac Documents copy (deleted
   ``[End section guide]`` and ``Your draft:``, blank section), bare author-year
   citation blocked by Gate 1, recovery against real opened PDFs, compile, and
   Mac Documents handoff via ``essay_system(action="copy_to_documents")``.
2. Independent reviewer ``FAIL`` blocking compile/approval, section revision,
   re-review ``PASS`` on the new ``ir_sha256``, student approval, and verified
   ``.docx`` + ``provenance.json`` compilation.
3. Version-2 clone (``essay_project(action="clone")``), stale staged confirmation
   refusal (``tx-stale``), post-approval draft mutation invalidating review &
   approval (``unreviewed-manuscript`` and ``student-approval-required``), clean
   re-review + re-approval + compile, and parent ``sequence.db`` immutability.
4. Corrupt/unreadable ``.pdf`` refused on ``save_evidence`` and retracted source
   blocked on Gate 1 / review / compile, replaced with a real opened PDF on disk,
   then passing gates and compiling cleanly.
"""

from __future__ import annotations

import json
import os
import re
import textwrap
import time
import zipfile
from pathlib import Path
from typing import Any

import pytest
from docx import Document
from helpers import make_standard_pdf
from openxml_audit import OpenXmlValidator

from essay_writer.install.mac_handoff import (
    MAC_HANDOFF_SECRET,
    sequence_mac_deliverables_dir,
)
from essay_writer.mcp.server_vnext import dispatch_reviewer_tool, dispatch_writer_tool
from essay_writer.store.sequence_db import SEQUENCE_DB_NAME, SequenceStore
from essay_writer.word.writing_sheet import (
    DRAFT_LABEL,
    DRAFT_PLACEHOLDER,
    GUIDE_END_MARKER,
    GUIDE_START_MARKER,
    WRITING_SHEET_NAME,
)
from essay_writer.workspace.paths import work_dir

_HEAT_SOURCES: tuple[tuple[str, str, str, str, str, str, str, str, str, str, str, str], ...] = (
    (
        "S1",
        "smith-2020.pdf",
        "Smith, J.",
        "2020",
        "Urban tree canopy cooling in dense neighbourhoods",
        "Journal of Urban Climate",
        "12",
        "1",
        "14-29",
        "14",
        "10.5555/urban-climate-01",
        "Street canopy expansion lowered peak afternoon air temperatures by two degrees across dense blocks.",
    ),
    (
        "S2",
        "jones-2021.pdf",
        "Jones, A.",
        "2021",
        "Reflective roof standards for residential retrofits",
        "Building Policy Review",
        "9",
        "3",
        "44-61",
        "44",
        "10.5555/urban-climate-02",
        "Reflective roof coatings reduced summer indoor peak heat loads across low-rise apartment stock.",
    ),
    (
        "S3",
        "patel-2022.pdf",
        "Patel, R.",
        "2022",
        "Permeable transit corridors and surface heat retention",
        "Cities and Environment",
        "15",
        "2",
        "88-104",
        "88",
        "10.5555/urban-climate-03",
        "Permeable paving moderated daytime heat retention along bus corridors and pedestrian crossings.",
    ),
    (
        "S4",
        "chen-2023.pdf",
        "Chen, L.",
        "2023",
        "Municipal heat action plans and community clinics",
        "Public Health Governance",
        "21",
        "4",
        "210-226",
        "210",
        "10.5555/urban-climate-04",
        "Coordinated municipal heat plans linked shaded transit stops with neighbourhood cooling centres.",
    ),
    (
        "S5",
        "garcia-2024.pdf",
        "Garcia, M.",
        "2024",
        "Equitable funding for urban blue-green infrastructure",
        "Environmental Equity Quarterly",
        "7",
        "1",
        "5-22",
        "5",
        "10.5555/urban-climate-05",
        "Targeted maintenance grants narrowed cooling access gaps between lower-income and affluent wards.",
    ),
)

_REPLACEMENT_SOURCE: tuple[str, str, str, str, str, str, str, str, str, str, str, str] = (
    "S5",
    "novak-2025.pdf",
    "Novak, T.",
    "2025",
    "District cooling microgrids for low-income housing estates",
    "Urban Energy Equity",
    "14",
    "2",
    "51-68",
    "51",
    "10.5555/urban-climate-06",
    "Shared district cooling microgrids lowered household energy burdens during heat waves.",
)


def _setup_vnext_env(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    with_mac_dir: bool = False,
) -> tuple[Path, Path]:
    home = tmp_path / "home"
    ws_root = tmp_path / "ws"
    mac_dir = home / "Documents" / "Essay Bot"
    home.mkdir(parents=True, exist_ok=True)
    ws_root.mkdir(parents=True, exist_ok=True)

    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("CLOUDSDK_CONFIG", str(home / ".config" / "gcloud"))
    monkeypatch.setenv("ESSAY_WRITER_ROOT", str(ws_root))
    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "off")
    for var in (
        "CONSENSUS_API_KEY",
        "OPENALEX_API_KEY",
        "XAI_API_KEY",
        "ESSAY_WRITER_UNPAYWALL_EMAIL",
        "GOOGLE_CLOUD_PROJECT",
        "GEMINI_API_KEY",
        "OPENROUTER_API_KEY",
        "ESSAY_WRITER_DECISION_MODEL",
        "ESSAY_WRITER_DECISION_RERANK",
        "ESSAY_WRITER_DECISION_AUDIT",
        "ESSAY_WRITER_DECISION_PROVIDER",
        "GOOGLE_APPLICATION_CREDENTIALS",
        MAC_HANDOFF_SECRET,
        "ESSAY_WRITER_MAC_HOME",
    ):
        monkeypatch.delenv(var, raising=False)
    if with_mac_dir:
        mac_dir.mkdir(parents=True, exist_ok=True)
        monkeypatch.setenv("ESSAY_WRITER_MAC_HOME", "open")
        monkeypatch.setenv(MAC_HANDOFF_SECRET, str(mac_dir))
    return ws_root, mac_dir


def _writer_ok(tool: str, args: dict[str, Any]) -> dict[str, Any]:
    res = dispatch_writer_tool(tool, args)
    assert res.is_error is False, f"{tool}({args.get('action')}) failed: {res}"
    assert res.structured_content is not None
    data = dict(res.structured_content)
    assert data.get("ok") is True, data
    return data


def _writer_err(tool: str, args: dict[str, Any]) -> dict[str, Any]:
    res = dispatch_writer_tool(tool, args)
    assert res.is_error is True, f"Expected error for {tool}({args.get('action')}): {res}"
    assert res.structured_content is not None
    data = dict(res.structured_content)
    assert data.get("ok") is False, data
    return data


def _reviewer_ok(args: dict[str, Any]) -> dict[str, Any]:
    res = dispatch_reviewer_tool("essay_review", args)
    assert res.is_error is False, f"essay_review({args.get('action')}) failed: {res}"
    assert res.structured_content is not None
    data = dict(res.structured_content)
    assert data.get("ok") is True, data
    return data


def _plant_real_pdfs(
    essay_id: str,
    rows: tuple[tuple[str, str, str, str, str, str, str, str, str, str, str, str], ...],
) -> list[dict[str, Any]]:
    folder = work_dir(essay_id)
    sources_dir = folder / "sources"
    sources_dir.mkdir(parents=True, exist_ok=True)
    records: list[dict[str, Any]] = []
    for (
        source_id,
        filename,
        author,
        year,
        title,
        journal,
        volume,
        issue,
        pages,
        printed_page,
        doi,
        quote,
    ) in rows:
        page_lines = [
            printed_page,
            *textwrap.wrap(f"{author} ({year}) {title}", width=65),
            *textwrap.wrap(f"{journal}, {volume}({issue}), pp. {pages}.", width=65),
            f"doi:{doi}",
            *textwrap.wrap(quote, width=65),
        ]
        pdf_bytes = make_standard_pdf([page_lines])
        (sources_dir / filename).write_bytes(pdf_bytes)
        records.append(
            {
                "source_id": source_id,
                "title": title,
                "authors": [author],
                "year": year,
                "doi": doi,
                "locator": f"sources/{filename}",
                "printed_pages": [printed_page],
                "quotes": [quote],
                "key_findings": [quote],
                "journal": journal,
                "volume": volume,
                "issue": issue,
                "pages": pages,
                "source_type": "journal_article",
            }
        )
    return records


def _save_heat_contract(essay_id: str, *, gather_floor: int = 5) -> dict[str, Any]:
    return _writer_ok(
        "essay_intake",
        {
            "action": "save_contract",
            "essay_id": essay_id,
            "question": "How can municipal heat adaptation policies reduce urban climate risk equitably?",
            "genre": "essay",
            "min_words": 60,
            "max_words": 800,
            "target_words": 280,
            "gather_floor": gather_floor,
            "required_headings": [
                "Introduction",
                "Canopy and Reflective Retrofits",
                "Transit Corridors and Surface Heat",
                "Governance and Equitable Funding",
                "Conclusion",
            ],
            "rubric_criteria": [
                {
                    "criterion": "Evidence and critical evaluation",
                    "weight_percent": 100.0,
                    "top_band_description": "Integrates verified evidence and municipal equity trade-offs.",
                }
            ],
        },
    )


def _pass_verdict(essay_id: str, inspected: dict[str, Any], summary: str) -> dict[str, Any]:
    return _reviewer_ok(
        {
            "action": "record_verdict",
            "essay_id": essay_id,
            "ir_sha256": inspected["data"]["ir_sha256"],
            "passed": True,
            "examiner_summary": summary,
            "rubric_rows": [
                {
                    "criterion": "Evidence and critical evaluation",
                    "feedback": "Integrates verified evidence and municipal equity trade-offs.",
                }
            ],
            "claim_support_notes": [
                {
                    "section_id": t["section_id"],
                    "sentence_id": t["sentence_id"],
                    "source_id": t["source_id"],
                    "essay_claim": "Cited claim reviewed against the opened source.",
                    "source_says": "Checked against the opened source excerpt.",
                    "severity": "supported",
                }
                for t in inspected["data"]["required_disposition_targets"]
            ],
        }
    )


def _heat_claim_nodes(s5_page: str = "5") -> list[dict[str, Any]]:
    return [
        {
            "claim_id": "c1",
            "section_id": "sec-1",
            "claim_text": "Dense urban areas need both physical cooling and fair district budgets.",
            "rhetorical_move": "argument",
            "evidence_refs": [
                {"source_id": "S1", "page": "14"},
                {"source_id": "S2", "page": "44"},
            ],
        },
        {
            "claim_id": "c2",
            "section_id": "sec-2",
            "claim_text": "Tree canopy and reflective roofs reinforce indoor and outdoor cooling.",
            "rhetorical_move": "case_analysis",
            "evidence_refs": [
                {"source_id": "S1", "page": "14"},
                {"source_id": "S2", "page": "44"},
            ],
        },
        {
            "claim_id": "c3",
            "section_id": "sec-3",
            "claim_text": "Permeable paving lowers daytime heat stress along transit corridors.",
            "rhetorical_move": "method_critique",
            "evidence_refs": [{"source_id": "S3", "page": "88"}],
        },
        {
            "claim_id": "c4",
            "section_id": "sec-4",
            "claim_text": "Community clinics and steady ward budgets keep heat protection fair.",
            "rhetorical_move": "counter_evidence",
            "evidence_refs": [
                {"source_id": "S4", "page": "210"},
                {"source_id": "S5", "page": s5_page},
            ],
        },
        {
            "claim_id": "c5",
            "section_id": "sec-5",
            "claim_text": "Equitable heat adaptation depends on pairing cooling assets with funding.",
            "rhetorical_move": "synthesis",
            "evidence_refs": [
                {"source_id": "S1", "page": "14"},
                {"source_id": "S5", "page": s5_page},
            ],
        },
    ]


def _clean_section_bodies(s5_page: str = "5") -> list[tuple[str, str, str]]:
    return [
        (
            "sec-1",
            "Introduction",
            (
                "Dense cities face sharper summer heat waves because dark roofs and paved streets "
                "hold daytime heat overnight. Local councils reduce this risk fairly only when "
                "physical cooling upgrades come with targeted support for lower-income wards "
                "[@S1, p. 14; @S2, p. 44]."
            ),
        ),
        (
            "sec-2",
            "Canopy and Reflective Retrofits",
            (
                "Outdoor shade and building upgrades work best together. Expanding street trees "
                "cut afternoon air heat across dense blocks [@S1, p. 14], while reflective roof "
                "coatings lowered indoor summer peak heat in low-rise apartments [@S2, p. 44]."
            ),
        ),
        (
            "sec-3",
            "Transit Corridors and Surface Heat",
            (
                "Commuters and older residents still face severe pavement heat while walking to "
                "bus stops. Urban street trials show permeable paving reduced daytime surface "
                "heat along busy bus routes and crossings [@S3, p. 88]."
            ),
        ),
        (
            "sec-4",
            "Governance and Equitable Funding",
            (
                "Cooling upgrades fall short without steady local budgets and public health links. "
                "City heat plans connecting shaded bus stops with local clinics strengthened heat "
                "alert safety [@S4, p. 210], and reliable funding narrowed cooling access gaps "
                f"across lower-income neighbourhoods [@S5, p. {s5_page}]."
            ),
        ),
        (
            "sec-5",
            "Conclusion",
            (
                "Fair urban heat adaptation combines street trees, cool roofs, and permeable bus "
                "corridors with steady ward budgets [@S1, p. 14; @S3, p. 88]. Pairing physical "
                f"cooling with social support keeps every neighbourhood safer [@S5, p. {s5_page}]."
            ),
        ),
    ]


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


def _assert_verified_docx_and_provenance(
    deliverables: dict[str, Any],
    *,
    expected_snippets: list[str],
    expected_surnames: tuple[str, ...],
    forbidden_snippets: tuple[str, ...] = (),
) -> Path:
    docx_path = Path(deliverables["docx_path"])
    prov_path = Path(deliverables["provenance_path"])
    assert docx_path.is_file(), docx_path
    assert prov_path.is_file(), prov_path

    with zipfile.ZipFile(docx_path) as zf:
        doc_xml = zf.read("word/document.xml").decode("utf-8")
        assert not any("stylesWithEffects" in name for name in zf.namelist())
    assert re.search(r"@S\d+", doc_xml) is None

    ooxml = OpenXmlValidator().validate(str(docx_path))
    assert ooxml.is_valid, [str(err) for err in ooxml.errors]

    doc = Document(str(docx_path))
    paragraphs = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
    full_text = "\n".join(paragraphs)
    assert re.search(r"@S\d+", full_text) is None, full_text
    for snippet in expected_snippets:
        assert snippet in full_text, (snippet, full_text)
    for forbidden in forbidden_snippets:
        assert forbidden not in full_text, (forbidden, full_text)

    ref_idx = next(i for i, text in enumerate(paragraphs) if text.casefold() == "references")
    ref_entries = paragraphs[ref_idx + 1 :]
    for surname in expected_surnames:
        assert any(surname in entry for entry in ref_entries), (surname, ref_entries)

    provenance = json.loads(prov_path.read_text(encoding="utf-8"))
    events = provenance.get("provenance_events") or []
    assert events and events[-1]["event_type"] == "compiled", events
    return docx_path


# ---------------------------------------------------------------------------
# Angry Path 1: Messy writing sheet + bare citation recovery + Mac copy
# ---------------------------------------------------------------------------


def test_vnext_angry_messy_writing_sheet_bare_citation_and_mac_copy(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Messy Mac-copy writing sheet + bare citation recover cleanly through compile and Mac handoff."""
    _ws_root, mac_dir = _setup_vnext_env(tmp_path, monkeypatch, with_mac_dir=True)
    essay_id = "MOD1011AA-1"
    title = "Equitable Municipal Heat Adaptation Policies"

    _writer_ok("essay_project", {"action": "create", "module": "MOD1011AA", "number": 1})
    records = _plant_real_pdfs(essay_id, _HEAT_SOURCES)
    _save_heat_contract(essay_id)
    _writer_ok(
        "essay_research", {"action": "save_evidence", "essay_id": essay_id, "records": records}
    )
    _writer_ok(
        "essay_research",
        {
            "action": "save_claim_graph",
            "essay_id": essay_id,
            "thesis_or_purpose": (
                "Municipal heat adaptation reduces climate risk fairly only when councils combine "
                "physical cooling measures with targeted ward funding."
            ),
            "nodes": _heat_claim_nodes(),
        },
    )
    _writer_ok("essay_research", {"action": "approve_plan", "essay_id": essay_id})

    # Create writing sheet -> verify both workspace copy and Mac Documents copy exist.
    created_ws = _writer_ok(
        "essay_draft",
        {
            "action": "writing_sheet_create",
            "essay_id": essay_id,
            "title": title,
            "sections": [
                {
                    "heading": "Introduction",
                    "bullets": ["State urban heat risk and thesis."],
                    "sources": ["@S1", "@S2"],
                },
                {
                    "heading": "Canopy and Reflective Retrofits",
                    "bullets": ["Compare trees and cool roofs."],
                    "sources": ["@S1", "@S2"],
                },
                {
                    "heading": "Transit Corridors and Surface Heat",
                    "bullets": ["Discuss permeable bus lanes."],
                    "sources": ["@S3"],
                },
                {
                    "heading": "Governance and Equitable Funding",
                    "bullets": ["Link clinics and ward grants."],
                    "sources": ["@S4", "@S5"],
                },
                {
                    "heading": "Conclusion",
                    "bullets": ["Summarise the combined argument."],
                    "sources": ["@S1", "@S5"],
                },
            ],
            "word_target": 280,
        },
    )
    assert created_ws["data"]["result"]["mac_copy"]["copied"] is True

    work_sheet = work_dir(essay_id) / WRITING_SHEET_NAME
    seq_mac = sequence_mac_deliverables_dir(essay_id)
    assert seq_mac is not None
    mac_sheet = seq_mac / WRITING_SHEET_NAME
    assert work_sheet.is_file() and mac_sheet.is_file()
    work_bytes_before = work_sheet.read_bytes()

    # Messy student edit ONLY on the Mac Documents copy:
    # - Deletes BOTH [End section guide] and Your draft: in Canopy and Reflective Retrofits
    # - Leaves Transit Corridors and Surface Heat blank (untouched placeholder)
    # - Types rough notes with an accidental bare citation (Patel, 2021) in Introduction
    _edit_writing_sheet_messy(
        mac_sheet,
        {
            "Introduction": [
                "Dense cities hold heat overnight and councils must pair cooling with fair budgets (Patel, 2021)."
            ],
            "Canopy and Reflective Retrofits": [
                "Street trees cooled blocks by two degrees while reflective roofs cut indoor peak heat [@S1, p. 14; @S2, p. 44]."
            ],
            "Governance and Equitable Funding": [
                "Heat plans linking clinics with shaded stops plus maintenance grants narrowed ward gaps [@S4, p. 210; @S5, p. 5]."
            ],
            "Conclusion": [
                "Physical cooling works fairly only when backed by steady district budgets [@S1, p. 14; @S5, p. 5]."
            ],
        },
        delete_end_and_label_for={"Canopy and Reflective Retrofits"},
    )
    _bump_mtime(mac_sheet, offset_seconds=5.0)
    assert work_sheet.read_bytes() == work_bytes_before

    # Import directly from the newer Mac copy without passing explicit seed_notes.
    imported = _writer_ok(
        "essay_draft",
        {"action": "writing_sheet_import", "essay_id": essay_id},
    )
    assert imported["data"]["imported_count"] == 4
    assert imported["data"]["writing_sheet"]["source_file"] == WRITING_SHEET_NAME
    store = SequenceStore.open_readonly(essay_id)
    ms_after_import = store.load_latest_manuscript()
    assert ms_after_import is not None
    seed_texts = [n.raw_text for n in ms_after_import.seed_notes]
    assert any("Street trees cooled blocks" in text for text in seed_texts)
    for scaffold in (GUIDE_START_MARKER, GUIDE_END_MARKER, DRAFT_LABEL, DRAFT_PLACEHOLDER):
        assert all(scaffold not in text for text in seed_texts)

    # Draft with a bare author-year citation (Patel, 2021) in Introduction -> Gate 1 MUST block!
    clean_sections = _clean_section_bodies()
    bad_intro = clean_sections[0][2].replace("[@S1, p. 14; @S2, p. 44]", "(Patel, 2021)")
    bad_commit = _writer_ok(
        "essay_draft",
        {
            "action": "commit_section",
            "essay_id": essay_id,
            "section_id": "sec-1",
            "heading": "Introduction",
            "title": title,
            "body_markdown": bad_intro,
        },
    )
    bad_codes = {b["code"] for b in bad_commit["data"]["gate_report"]["blockers"]}
    assert "citation-raw-author-year" in bad_codes, bad_commit

    for sec_id, heading, body in clean_sections[1:]:
        _writer_ok(
            "essay_draft",
            {
                "action": "commit_section",
                "essay_id": essay_id,
                "section_id": sec_id,
                "heading": heading,
                "body_markdown": body,
            },
        )

    # Reviewer cannot seal PASS while bare citation blocker stands, and compile refuses.
    blocked_inspect = _reviewer_ok({"action": "inspect", "essay_id": essay_id})
    blocked_verdict = _pass_verdict(
        essay_id,
        blocked_inspect,
        "Blocked by required citation checks before fixing the bare citation.",
    )
    assert blocked_verdict["data"]["verdict"]["passed"] is False
    assert blocked_verdict["data"]["blocked_by_required_checks"] is True

    compile_blocked = _writer_err("essay_compile", {"action": "compile", "essay_id": essay_id})
    assert compile_blocked["error_code"] in {"unreviewed-manuscript", "gate-blockers"}

    # Recover: replace bare citation in Introduction with real verified PDF markers [@S1, p. 14; @S2, p. 44].
    fixed_commit = _writer_ok(
        "essay_draft",
        {
            "action": "commit_section",
            "essay_id": essay_id,
            "section_id": "sec-1",
            "heading": "Introduction",
            "title": title,
            "body_markdown": clean_sections[0][2],
        },
    )
    assert fixed_commit["data"]["gate_report"]["passed"] is True, fixed_commit

    inspected = _reviewer_ok({"action": "inspect", "essay_id": essay_id})
    assert inspected["data"]["review_context"]["gate_report"]["passed"] is True
    passed_verdict = _pass_verdict(
        essay_id,
        inspected,
        "Verified citations and evidence satisfy the saved rubric criterion.",
    )
    assert passed_verdict["data"]["verdict"]["passed"] is True

    _writer_ok("essay_compile", {"action": "approve_draft", "essay_id": essay_id})
    compiled = _writer_ok("essay_compile", {"action": "compile", "essay_id": essay_id})
    deliverables = compiled["data"]["deliverables"]
    _assert_verified_docx_and_provenance(
        deliverables,
        expected_snippets=[
            "Dense cities face sharper summer heat waves",
            "Outdoor shade and building upgrades work best together",
            "permeable paving reduced daytime surface heat",
        ],
        expected_surnames=("Smith", "Jones", "Patel", "Chen", "Garcia"),
        forbidden_snippets=("(Patel, 2021)", GUIDE_START_MARKER, DRAFT_PLACEHOLDER),
    )

    # Copy compiled deliverables to the Mac Documents folder via essay_system(action="copy_to_documents").
    copied = _writer_ok(
        "essay_system",
        {
            "action": "copy_to_documents",
            "essay_id": essay_id,
            "documents_dir": str(mac_dir),
        },
    )
    copies = copied["data"]["copies"]
    assert len(copies) == 3
    assert all(item["copied"] is True for item in copies)
    copied_paths = [Path(item["path"]) for item in copies]
    assert any(p.name == "MOD1011AA-final.docx" and p.is_file() for p in copied_paths), copied_paths


# ---------------------------------------------------------------------------
# Angry Path 2: Independent reviewer FAIL -> revise -> re-review PASS -> compile
# ---------------------------------------------------------------------------


def test_vnext_angry_reviewer_fail_revise_rereview_pass_and_compile(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reviewer FAIL blocks compile until writer revises, reviewer seals PASS on new hash, and student approves."""
    _setup_vnext_env(tmp_path, monkeypatch)
    essay_id = "MOD1012AA-1"
    title = "Equitable Municipal Heat Adaptation Policies"

    _writer_ok("essay_project", {"action": "create", "module": "MOD1012AA", "number": 1})
    records = _plant_real_pdfs(essay_id, _HEAT_SOURCES)
    _save_heat_contract(essay_id)
    _writer_ok(
        "essay_research", {"action": "save_evidence", "essay_id": essay_id, "records": records}
    )
    _writer_ok(
        "essay_research",
        {
            "action": "save_claim_graph",
            "essay_id": essay_id,
            "thesis_or_purpose": "Municipal heat policy works equitably when cooling and funding align.",
            "nodes": _heat_claim_nodes(),
        },
    )
    _writer_ok("essay_research", {"action": "approve_plan", "essay_id": essay_id})
    _writer_ok("essay_draft", {"action": "writing_sheet_skip", "essay_id": essay_id})

    sections = _clean_section_bodies()
    for idx, (sec_id, heading, body) in enumerate(sections):
        args: dict[str, Any] = {
            "action": "commit_section",
            "essay_id": essay_id,
            "section_id": sec_id,
            "heading": heading,
            "body_markdown": body,
        }
        if idx == 0:
            args["title"] = title
        _writer_ok("essay_draft", args)

    # Independent reviewer inspects and records FAIL with concrete revision ticket.
    inspected_v1 = _reviewer_ok({"action": "inspect", "essay_id": essay_id})
    ir_sha_v1 = inspected_v1["data"]["review_context"]["manuscript"]["ir_sha256"]
    assert inspected_v1["data"]["review_context"]["gate_report"]["passed"] is True

    fail_verdict = _reviewer_ok(
        {
            "action": "record_verdict",
            "essay_id": essay_id,
            "ir_sha256": ir_sha_v1,
            "passed": False,
            "examiner_summary": "Needs revision: link clinic heat alerts to shaded transit stops.",
            "craft_findings": [
                {
                    "code": "reviewer-clinic-link-missing",
                    "severity": "blocker",
                    "gate_group": "claim_graph",
                    "section_id": "sec-4",
                    "message": "Explain how clinic staff coordinate heat alerts with shaded transit stops.",
                }
            ],
            "revision_tickets": [
                {
                    "ticket_id": "rev-1",
                    "section_id": "sec-4",
                    "suggested_action": "Add one concrete sentence linking clinic heat alerts to shaded bus shelters.",
                    "reason": "Strengthens governance evidence.",
                }
            ],
        }
    )
    assert fail_verdict["data"]["verdict"]["passed"] is False
    assert fail_verdict["data"]["verdict"]["ir_sha256"] == ir_sha_v1

    # While FAIL stands, compile preview reports not ready, approve_draft and compile refuse.
    prev_after_fail = _writer_ok("essay_compile", {"action": "preview", "essay_id": essay_id})
    assert prev_after_fail["data"]["ready"] is False
    assert prev_after_fail["data"]["review_passed"] is False

    approve_blocked = _writer_err(
        "essay_compile", {"action": "approve_draft", "essay_id": essay_id}
    )
    assert approve_blocked["error_code"] == "unreviewed-manuscript"
    compile_blocked = _writer_err("essay_compile", {"action": "compile", "essay_id": essay_id})
    assert compile_blocked["error_code"] == "unreviewed-manuscript"

    # Writer revises sec-4 addressing the reviewer's revision ticket.
    revised_sentence = (
        "Joint alert protocols let clinic nurses guide older commuters toward shaded bus "
        "shelters during heat warnings [@S3, p. 88; @S4, p. 210]."
    )
    revised_sec4 = f"{sections[3][2]} {revised_sentence}"
    rev_commit = _writer_ok(
        "essay_draft",
        {
            "action": "commit_section",
            "essay_id": essay_id,
            "section_id": "sec-4",
            "heading": "Governance and Equitable Funding",
            "body_markdown": revised_sec4,
        },
    )
    ir_sha_v2 = rev_commit["data"]["ir_sha256"]
    assert ir_sha_v2 != ir_sha_v1
    assert rev_commit["data"]["gate_report"]["passed"] is True

    # Independent reviewer re-inspects and seals PASS on the new ir_sha256.
    inspected_v2 = _reviewer_ok({"action": "inspect", "essay_id": essay_id})
    assert inspected_v2["data"]["review_context"]["manuscript"]["ir_sha256"] == ir_sha_v2
    pass_verdict = _pass_verdict(
        essay_id,
        inspected_v2,
        "Revised section 4 addresses the governance link and satisfies the rubric.",
    )
    assert pass_verdict["data"]["verdict"]["passed"] is True
    assert pass_verdict["data"]["verdict"]["ir_sha256"] == ir_sha_v2

    # Student approves and compiles verified .docx + provenance.json.
    _writer_ok("essay_compile", {"action": "approve_draft", "essay_id": essay_id})
    compiled = _writer_ok("essay_compile", {"action": "compile", "essay_id": essay_id})
    _assert_verified_docx_and_provenance(
        compiled["data"]["deliverables"],
        expected_snippets=[
            "Joint alert protocols let clinic nurses guide older commuters",
            "Outdoor shade and building upgrades work best together",
        ],
        expected_surnames=("Smith", "Jones", "Patel", "Chen", "Garcia"),
    )


# ---------------------------------------------------------------------------
# Angry Path 3: Version-2 clone + stale confirmation & approval recovery
# ---------------------------------------------------------------------------


def test_vnext_angry_version2_clone_and_stale_confirmation_approval_recovery(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Version-2 clone preserves parent sequence.db and refuses stale staged confirms & stale approvals."""
    _setup_vnext_env(tmp_path, monkeypatch)
    module = "MOD1013AA"
    seq1 = f"{module}-1"
    title = "Equitable Municipal Heat Adaptation Policies"

    # Build and compile Version 1 first.
    _writer_ok("essay_project", {"action": "create", "module": module, "number": 1})
    records_v1 = _plant_real_pdfs(seq1, _HEAT_SOURCES)
    _save_heat_contract(seq1)
    _writer_ok(
        "essay_research", {"action": "save_evidence", "essay_id": seq1, "records": records_v1}
    )
    _writer_ok(
        "essay_research",
        {
            "action": "save_claim_graph",
            "essay_id": seq1,
            "thesis_or_purpose": "Urban heat policy must pair cooling assets with fair ward budgets.",
            "nodes": _heat_claim_nodes(),
        },
    )
    _writer_ok("essay_research", {"action": "approve_plan", "essay_id": seq1})
    _writer_ok("essay_draft", {"action": "writing_sheet_skip", "essay_id": seq1})
    for idx, (sec_id, heading, body) in enumerate(_clean_section_bodies()):
        args: dict[str, Any] = {
            "action": "commit_section",
            "essay_id": seq1,
            "section_id": sec_id,
            "heading": heading,
            "body_markdown": body,
        }
        if idx == 0:
            args["title"] = title
        _writer_ok("essay_draft", args)
    insp_seq1 = _reviewer_ok({"action": "inspect", "essay_id": seq1})
    _pass_verdict(seq1, insp_seq1, "Version 1 integrates verified evidence across the rubric.")
    _writer_ok("essay_compile", {"action": "approve_draft", "essay_id": seq1})
    _writer_ok("essay_compile", {"action": "compile", "essay_id": seq1})

    parent_db = work_dir(seq1) / SEQUENCE_DB_NAME
    parent_db_before = parent_db.read_bytes()

    # Clone MOD1013AA-1 -> MOD1013AA-2.
    cloned = _writer_ok(
        "essay_project",
        {"action": "clone", "module": module, "parent": seq1},
    )
    seq2 = str(cloned["essay_id"])
    assert seq2 == f"{module}-2"

    # Set up Version 2 with replacement source S5 (Novak, 2025).
    v2_rows = (*_HEAT_SOURCES[:4], _REPLACEMENT_SOURCE)
    records_v2 = _plant_real_pdfs(seq2, v2_rows)
    _save_heat_contract(seq2)
    _writer_ok(
        "essay_research", {"action": "save_evidence", "essay_id": seq2, "records": records_v2}
    )
    _writer_ok(
        "essay_research",
        {
            "action": "save_claim_graph",
            "essay_id": seq2,
            "thesis_or_purpose": "Version 2 pairs canopy and transit shade with district cooling microgrids.",
            "nodes": _heat_claim_nodes(s5_page="51"),
        },
    )
    _writer_ok("essay_research", {"action": "approve_plan", "essay_id": seq2})
    _writer_ok("essay_draft", {"action": "writing_sheet_skip", "essay_id": seq2})

    v2_sections = _clean_section_bodies(s5_page="51")
    _writer_ok(
        "essay_draft",
        {
            "action": "commit_section",
            "essay_id": seq2,
            "section_id": v2_sections[0][0],
            "heading": v2_sections[0][1],
            "title": title,
            "body_markdown": v2_sections[0][2],
        },
    )

    # Stage a preview for sec-2, then mutate sec-1 -> confirming the staged tx_id MUST refuse as tx-stale!
    staged = _writer_ok(
        "essay_draft",
        {
            "action": "commit_section",
            "essay_id": seq2,
            "section_id": v2_sections[1][0],
            "heading": v2_sections[1][1],
            "body_markdown": v2_sections[1][2],
            "stage_preview": True,
        },
    )
    stale_tx_id = staged["data"]["tx_id"]

    _writer_ok(
        "essay_draft",
        {
            "action": "commit_section",
            "essay_id": seq2,
            "section_id": v2_sections[0][0],
            "heading": v2_sections[0][1],
            "title": title,
            "body_markdown": (
                v2_sections[0][2]
                + " District microgrids also cushion vulnerable renters during heat alerts [@S5, p. 51]."
            ),
        },
    )

    stale_confirm = _writer_err(
        "essay_draft",
        {"action": "confirm_action", "essay_id": seq2, "tx_id": stale_tx_id},
    )
    assert stale_confirm["error_code"] == "tx-stale", stale_confirm

    # Commit remaining sections cleanly, review PASS, and approve draft.
    for sec_id, heading, body in v2_sections[1:]:
        _writer_ok(
            "essay_draft",
            {
                "action": "commit_section",
                "essay_id": seq2,
                "section_id": sec_id,
                "heading": heading,
                "body_markdown": body,
            },
        )
    insp_seq2_a = _reviewer_ok({"action": "inspect", "essay_id": seq2})
    _pass_verdict(seq2, insp_seq2_a, "Version 2 initial draft satisfies the saved rubric.")
    _writer_ok("essay_compile", {"action": "approve_draft", "essay_id": seq2})

    # Mutate draft AFTER student approval -> invalidates both review hash and approval hash!
    _writer_ok(
        "essay_draft",
        {
            "action": "commit_section",
            "essay_id": seq2,
            "section_id": "sec-5",
            "heading": "Conclusion",
            "body_markdown": (
                v2_sections[4][2]
                + " Shared district cooling microgrids lower household energy stress over time [@S5, p. 51]."
            ),
        },
    )
    unreviewed_err = _writer_err("essay_compile", {"action": "compile", "essay_id": seq2})
    assert unreviewed_err["error_code"] == "unreviewed-manuscript", unreviewed_err

    # Re-review PASS on the mutated draft -> without fresh student approval, compile MUST refuse!
    insp_seq2_b = _reviewer_ok({"action": "inspect", "essay_id": seq2})
    _pass_verdict(seq2, insp_seq2_b, "Version 2 revised draft satisfies the saved rubric.")
    approval_err = _writer_err("essay_compile", {"action": "compile", "essay_id": seq2})
    assert approval_err["error_code"] == "student-approval-required", approval_err

    # Re-approve draft and compile Version 2 cleanly.
    _writer_ok("essay_compile", {"action": "approve_draft", "essay_id": seq2})
    compiled_v2 = _writer_ok("essay_compile", {"action": "compile", "essay_id": seq2})
    _assert_verified_docx_and_provenance(
        compiled_v2["data"]["deliverables"],
        expected_snippets=[
            "Shared district cooling microgrids lower household energy stress over time",
        ],
        expected_surnames=("Smith", "Jones", "Patel", "Chen", "Novak"),
        forbidden_snippets=("Garcia, M.",),
    )

    # Parent Version 1 sequence.db bytes were never mutated.
    assert parent_db.read_bytes() == parent_db_before


# ---------------------------------------------------------------------------
# Angry Path 4: Corrupt PDF + retracted paper recovery
# ---------------------------------------------------------------------------


def test_vnext_angry_corrupt_pdf_and_retracted_source_recovery(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Corrupt PDF refuses on save_evidence, retracted paper blocks gates/compile, then real PDF recovers."""
    _setup_vnext_env(tmp_path, monkeypatch)
    essay_id = "MOD1014AA-1"
    title = "Equitable Municipal Heat Adaptation Policies"

    _writer_ok("essay_project", {"action": "create", "module": "MOD1014AA", "number": 1})
    _save_heat_contract(essay_id)
    four_clean = _plant_real_pdfs(essay_id, _HEAT_SOURCES[:4])
    sources_dir = work_dir(essay_id) / "sources"

    # 1. Corrupt non-PDF bytes placed as corrupt-paper.pdf -> refused cleanly on save_evidence!
    corrupt_pdf = sources_dir / "corrupt-paper.pdf"
    corrupt_pdf.write_bytes(b"NOT A VALID PDF CORRUPT BYTES\x00\xff\xfe")
    corrupt_record = {
        "source_id": "S5",
        "title": "Unreadable urban heat file",
        "authors": ["Broken, X."],
        "year": "2022",
        "doi": "10.5555/urban-climate-corrupt",
        "locator": "sources/corrupt-paper.pdf",
    }
    bad_corrupt = _writer_err(
        "essay_research",
        {
            "action": "save_evidence",
            "essay_id": essay_id,
            "records": [*four_clean, corrupt_record],
        },
    )
    assert bad_corrupt["ok"] is False
    # Zero half-written evidence stored in sequence.db after refusal.
    assert SequenceStore.open_readonly(essay_id).load_evidence() is None

    # 2. Retracted paper (valid PDF bytes, retracted=True) -> blocked cleanly on Gate 1 / review / compile!
    retracted_pdf = sources_dir / "retracted-paper.pdf"
    retracted_pdf.write_bytes(
        make_standard_pdf(
            [
                [
                    "7",
                    "Fraud, Z. (2019) Fabricated urban heat data",
                    "Fabricated cooling figures claimed unreal temperature drops across urban blocks.",
                ]
            ]
        )
    )
    retracted_record = {
        "source_id": "S5",
        "title": "Fabricated urban heat data",
        "authors": ["Fraud, Z."],
        "year": "2019",
        "doi": "10.5555/urban-climate-retracted",
        "locator": "sources/retracted-paper.pdf",
        "printed_pages": ["7"],
        "retracted": True,
        "journal": "Bad Journal",
        "volume": "4",
        "issue": "1",
        "pages": "1-9",
        "source_type": "journal_article",
    }
    _writer_ok(
        "essay_research",
        {
            "action": "save_evidence",
            "essay_id": essay_id,
            "records": [*four_clean, retracted_record],
        },
    )
    _writer_ok(
        "essay_research",
        {
            "action": "save_claim_graph",
            "essay_id": essay_id,
            "thesis_or_purpose": "Municipal heat adaptation pairs cooling assets with fair funding.",
            "nodes": _heat_claim_nodes(s5_page="7"),
        },
    )
    _writer_ok("essay_research", {"action": "approve_plan", "essay_id": essay_id})
    _writer_ok("essay_draft", {"action": "writing_sheet_skip", "essay_id": essay_id})

    for idx, (sec_id, heading, body) in enumerate(_clean_section_bodies(s5_page="7")):
        args: dict[str, Any] = {
            "action": "commit_section",
            "essay_id": essay_id,
            "section_id": sec_id,
            "heading": heading,
            "body_markdown": body,
        }
        if idx == 0:
            args["title"] = title
        _writer_ok("essay_draft", args)

    gates_retracted = _writer_ok("essay_draft", {"action": "gates", "essay_id": essay_id})
    retracted_codes = {b["code"] for b in gates_retracted["data"]["gate_report"]["blockers"]}
    assert "citation-retracted-source" in retracted_codes, gates_retracted

    insp_retracted = _reviewer_ok({"action": "inspect", "essay_id": essay_id})
    verdict_blocked = _pass_verdict(
        essay_id,
        insp_retracted,
        "Blocked by required source checks due to the retracted paper.",
    )
    assert verdict_blocked["data"]["verdict"]["passed"] is False
    assert verdict_blocked["data"]["blocked_by_required_checks"] is True

    compile_blocked = _writer_err("essay_compile", {"action": "compile", "essay_id": essay_id})
    assert compile_blocked["error_code"] in {"unreviewed-manuscript", "gate-blockers"}

    # 3. Recovery: remove corrupt & retracted files, plant real opened replacement PDF (Novak, 2025).
    corrupt_pdf.unlink()
    retracted_pdf.unlink()
    replacement_list = _plant_real_pdfs(essay_id, (_REPLACEMENT_SOURCE,))
    clean_five = [*four_clean, *replacement_list]
    _writer_ok(
        "essay_research",
        {"action": "save_evidence", "essay_id": essay_id, "records": clean_five},
    )
    _writer_ok(
        "essay_research",
        {
            "action": "save_claim_graph",
            "essay_id": essay_id,
            "thesis_or_purpose": "Municipal heat adaptation pairs cooling assets with district cooling microgrids.",
            "nodes": _heat_claim_nodes(s5_page="51"),
        },
    )
    _writer_ok("essay_research", {"action": "approve_plan", "essay_id": essay_id})

    # Update sections citing S5 to use Novak's verified printed page 51.
    clean_v2 = _clean_section_bodies(s5_page="51")
    for sec_id, heading, body in clean_v2[3:]:
        _writer_ok(
            "essay_draft",
            {
                "action": "commit_section",
                "essay_id": essay_id,
                "section_id": sec_id,
                "heading": heading,
                "body_markdown": body,
            },
        )

    gates_ok = _writer_ok("essay_draft", {"action": "gates", "essay_id": essay_id})
    assert gates_ok["data"]["gate_report"]["passed"] is True, gates_ok

    insp_ok = _reviewer_ok({"action": "inspect", "essay_id": essay_id})
    verdict_ok = _pass_verdict(
        essay_id,
        insp_ok,
        "Replacement source verifies all claims and satisfies the saved rubric.",
    )
    assert verdict_ok["data"]["verdict"]["passed"] is True

    _writer_ok("essay_compile", {"action": "approve_draft", "essay_id": essay_id})
    compiled = _writer_ok("essay_compile", {"action": "compile", "essay_id": essay_id})
    _assert_verified_docx_and_provenance(
        compiled["data"]["deliverables"],
        expected_snippets=[
            "Dense cities face sharper summer heat waves",
            "Outdoor shade and building upgrades work best together",
        ],
        expected_surnames=("Smith", "Jones", "Patel", "Chen", "Novak"),
        forbidden_snippets=("Broken", "Fraud", "Fabricated"),
    )
