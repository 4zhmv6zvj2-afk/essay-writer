"""Tests for the private stdlib HTML evidence map renderer and Phase 5 export."""

from __future__ import annotations

import ast
import hashlib
import os
import re
import sys
from pathlib import Path

import pytest
from helpers import make_standard_pdf, setup_workspace

from essay_writer.domain.ir import (
    AssignmentContract,
    ClaimGraph,
    ClaimNode,
    CoverSpec,
    EvidenceCatalog,
    EvidenceRecord,
    EvidenceSpanRef,
    RubricRow,
    WordBand,
)
from essay_writer.domain.stylometry import compute_stylometric_profile
from essay_writer.engine.compiler import CompileError, CompileResult, compile_deliverables
from essay_writer.engine.fsm import commit_section
from essay_writer.engine.reviewer import (
    build_review_verdict,
    inspect_for_review,
    record_review_verdict,
)
from essay_writer.install.mac_handoff import DELIVERABLE_SUFFIXES, copy_deliverable_to_mac
from essay_writer.mcp.server_vnext import dispatch_writer_tool
from essay_writer.store.sequence_db import SequenceStore, is_recorded_compiled_deliverable
from essay_writer.word.docx_primitives import open_docx_safe, paragraph_text
from essay_writer.workspace.paths import sequence_dir

REPO = Path(__file__).resolve().parents[1]
EVIDENCE_MAP_PATH = REPO / "src" / "essay_ui" / "evidence_map.py"

_FORBIDDEN_UI_IO_MODULES = frozenset(
    {
        "essay_writer",
        "os",
        "pathlib",
        "io",
        "sqlite3",
        "fcntl",
        "subprocess",
        "socket",
        "urllib",
        "http",
        "shutil",
        "tempfile",
        "importlib",
        "ctypes",
        "docx",
        "pypdfium2",
        "mcp",
    }
)
_INLINE_EVENT_HANDLER_RE = re.compile(r"<[^>]+?\bon[a-z]+\s*=", re.IGNORECASE)
_BIDI_CHARS = "\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"


def _docx_all_text(path: Path) -> str:
    doc = open_docx_safe(path)
    return "\n".join(paragraph_text(p) for p in doc.paragraphs if paragraph_text(p).strip())


def _setup_ready_sequence(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    module: str = "URB7010",
    number: int = 1,
) -> tuple[Path, str, Path, SequenceStore]:
    root = setup_workspace(tmp_path, monkeypatch)
    seq_id = f"{module}-{number}"
    folder = sequence_dir(module, number)
    sources_dir = folder / "sources"
    sources_dir.mkdir(parents=True, exist_ok=True)

    smith_bytes = make_standard_pdf(
        [
            [
                "12",
                "Urban Congestion Pricing in Practice",
                "Peak traffic dropped by 18 percent across the inner cordon.",
            ],
            ["13", "Bus lane travel times improved across all monitored corridors."],
            ["14", "Dedicated cordon receipts funded regional bus expansion."],
        ]
    )
    jones_bytes = make_standard_pdf(
        [
            [
                "4",
                "Rural Commuter Equity Impacts",
                "Household expenditure survey across outer districts.",
            ],
            ["5", "Rural shift workers lacked viable early-morning bus alternatives."],
            ["6", "Targeted fare discounts reduced commuter cost burdens."],
        ]
    )
    (sources_dir / "smith-2023.pdf").write_bytes(smith_bytes)
    (sources_dir / "jones-2024.pdf").write_bytes(jones_bytes)

    store = SequenceStore(seq_id)
    contract = AssignmentContract(
        brief_sha256="a" * 64,
        rubric_sha256="b" * 64,
        genre="essay",
        question="Does urban congestion pricing reduce emissions without harming rural commuters?",
        word_band=WordBand(min_words=30, max_words=2500, target_words=1500),
        cover_spec=CoverSpec(
            required_fields=("Module", "Title"),
            field_values=(
                ("Module", module),
                ("Title", "Urban Congestion Pricing and Rural Commuter Equity"),
            ),
        ),
        required_headings=("Introduction", "Equity Analysis", "Conclusion"),
        rubric_criteria=(
            RubricRow(
                criterion="Critical synthesis",
                weight_percent=50.0,
                top_band_description="Integrates contrasting empirical studies with clear judgement.",
            ),
            RubricRow(
                criterion="Evidence & referencing",
                weight_percent=50.0,
                top_band_description="Accurate Harvard citations tied to printed page numbers.",
            ),
        ),
        gather_floor=2,
    )
    store.save_contract(contract, actor="student")
    profile = compute_stylometric_profile(
        [
            "Cities test road fees to cut morning traffic. Some drivers switch to rail quickly. "
            "Others still need cars for long rural trips."
        ],
        mode="student_samples",
        sample_hashes=("sample-1",),
    )
    store.save_profile(profile, actor="student")

    evidence = EvidenceCatalog(
        records=(
            EvidenceRecord(
                source_id="S1",
                title="Urban Congestion Pricing in Practice",
                authors=("Smith, J.",),
                year="2023",
                doi="10.1000/example.s1",
                locator="sources/smith-2023.pdf",
                file_sha256=hashlib.sha256(smith_bytes).hexdigest(),
                printed_pages=("12", "13", "14"),
                quotes=("Peak traffic dropped by 18 percent across the inner cordon.",),
                key_findings=("Peak car trips fell 18 percent after cordon launch.",),
                journal="Transport Policy",
                volume="128",
                issue="2",
                pages="12-14",
            ),
            EvidenceRecord(
                source_id="S2",
                title="Rural Commuter Equity Impacts",
                authors=("Jones, A.", "Lee, K."),
                year="2024",
                doi="10.1000/example.s2",
                locator="sources/jones-2024.pdf",
                file_sha256=hashlib.sha256(jones_bytes).hexdigest(),
                printed_pages=("4", "5", "6"),
                quotes=("Rural shift workers lacked viable early-morning bus alternatives.",),
                key_findings=("Low-income outer commuters paid a higher income share.",),
                journal="Journal of Transport Geography",
                volume="114",
                issue="1",
                pages="4-6",
            ),
        )
    )
    store.save_evidence(evidence, actor="system")

    claim_graph = ClaimGraph(
        thesis_or_purpose=(
            "Urban congestion charges cut peak emissions quickly, but fair outcomes depend on "
            "reinvesting toll revenue into rural transit links."
        ),
        nodes=(
            ClaimNode(
                claim_id="c1",
                section_id="sec-intro",
                claim_text="Cordon charges lower peak inner-city car volume within months.",
                rhetorical_move="argument",
                evidence_refs=(
                    EvidenceSpanRef(
                        source_id="S1",
                        page="12",
                        quote_or_fact="Peak traffic dropped by 18 percent across the inner cordon.",
                    ),
                ),
            ),
            ClaimNode(
                claim_id="c2",
                section_id="sec-analysis",
                claim_text="Outer-ring commuters face uneven costs where bus links stay thin.",
                rhetorical_move="counter_evidence",
                evidence_refs=(
                    EvidenceSpanRef(
                        source_id="S2",
                        page="5",
                        quote_or_fact="Rural shift workers lacked viable early-morning bus alternatives.",
                    ),
                ),
            ),
            ClaimNode(
                claim_id="c3",
                section_id="sec-conclusion",
                claim_text="Combining cordon tolls with targeted rural transit rebates balances both goals.",
                rhetorical_move="synthesis",
                evidence_refs=(
                    EvidenceSpanRef(source_id="S1", page="14"),
                    EvidenceSpanRef(source_id="S2", page="6"),
                ),
            ),
        ),
    )
    store.save_claim_graph(claim_graph, actor="assistant")
    store.approve_plan(actor="student")
    store.set_writing_sheet_status("skipped", actor="student")

    commit_section(
        store,
        "sec-intro",
        "Introduction",
        (
            "City road charges cut peak car queues fast after launch [@S1, p. 12]. "
            "Drivers in central zones shifted away from rush-hour trips within months."
        ),
        title="Urban Congestion Pricing and Rural Commuter Equity",
    )
    commit_section(
        store,
        "sec-analysis",
        "Equity Analysis",
        (
            "The policy makes rural shift workers pay more when bus lines stay scarce [@S2, p. 5]. "
            "Households living outside rail corridors absorb a larger share of daily travel costs."
        ),
    )
    res3 = commit_section(
        store,
        "sec-conclusion",
        "Conclusion",
        (
            "Reinvesting toll income into rural buses makes the road charge fairer [@S1, p. 14; @S2, p. 6]. "
            "Clear revenue ring-fencing keeps emission cuts intact while easing pressure on outer workers."
        ),
    )
    assert res3.gate_report.passed is True

    review_ctx = inspect_for_review(seq_id)
    verdict = build_review_verdict(
        review_ctx,
        passed=True,
        rubric_rows=contract.rubric_criteria,
    )
    record_review_verdict(seq_id, verdict)
    store.approve_draft_for_compile(res3.manuscript.ir_sha256, actor="student")
    return root, seq_id, folder, store


def test_evidence_map_module_is_pure_stdlib_zero_io() -> None:
    assert EVIDENCE_MAP_PATH.is_file()
    tree = ast.parse(EVIDENCE_MAP_PATH.read_text(encoding="utf-8"))
    roots: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            roots.extend(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            roots.append(node.module.split(".")[0])
    for mod in roots:
        assert mod not in _FORBIDDEN_UI_IO_MODULES, f"Forbidden import in evidence_map.py: {mod}"
        assert mod == "essay_ui" or mod in sys.stdlib_module_names, (
            f"Non-stdlib import in evidence_map.py: {mod}"
        )


def test_build_evidence_map_html_valid_links_banner_csp_and_theme() -> None:
    from essay_ui import (
        EVIDENCE_MAP_CSP,
        NON_SUBMISSION_NOTICE,
        EvidenceMapEntry,
        EvidenceMapExcerpt,
        EvidenceMapPageRef,
        build_evidence_map_html,
    )

    doc = build_evidence_map_html(
        essay_title="Urban Congestion Pricing",
        essay_id="URB7010-1",
        referencing_style_label="Harvard (Cite Them Right, UK)",
        compiled_at="2026-04-12T10:30:00+00:00",
        essay_question="Does congestion pricing reduce emissions fairly?",
        word_count=1840,
        entries=(
            EvidenceMapEntry(
                source_id="S1",
                title="Urban Congestion Pricing in Practice",
                short_citation="Smith (2023)",
                formatted_reference="Smith, J. (2023) 'Urban congestion pricing in practice', Transport Policy, 128(2), pp. 12-14.",
                local_pdf_path="sources/Smith (2023) draft.pdf",
                cited_pages=(
                    EvidenceMapPageRef(printed_page="12", pdf_page=1),
                    EvidenceMapPageRef(printed_page="14", pdf_page=3),
                ),
                excerpts=(
                    EvidenceMapExcerpt(
                        text="City road charges cut peak car queues fast after launch.",
                        section_heading="Introduction",
                        page="12",
                        pdf_page=1,
                    ),
                ),
                quotes=("Peak traffic dropped by 18 percent across the inner cordon.",),
            ),
            EvidenceMapEntry(
                source_id="S2",
                title="Rural Commuter Equity Impacts",
                short_citation="Jones & Lee (2024)",
                formatted_reference="Jones, A. and Lee, K. (2024) 'Rural commuter equity impacts', Journal of Transport Geography, 114(1), pp. 4-6.",
                local_pdf_path=None,
                cited_pages=(EvidenceMapPageRef(printed_page="5", pdf_page=None),),
                excerpts=(),
                quotes=(),
            ),
        ),
    )

    assert doc.startswith("<!DOCTYPE html>")
    assert NON_SUBMISSION_NOTICE == "For your own checking — do not submit"
    assert NON_SUBMISSION_NOTICE in doc
    assert f'<meta http-equiv="Content-Security-Policy" content="{EVIDENCE_MAP_CSP}">' in doc
    assert "default-src 'none'" in doc
    assert "style-src 'unsafe-inline'" in doc
    assert "base-uri 'none'" in doc
    assert "form-action 'none'" in doc
    assert "<script" not in doc.lower()
    assert _INLINE_EVENT_HANDLER_RE.search(doc) is None
    assert "prefers-color-scheme: dark" in doc
    assert "--ui-bg-primary" in doc
    assert "http://" not in doc
    assert "https://" not in doc

    # Valid relative local PDF links with percent-encoded spaces/parens and physical page anchors
    assert 'href="sources/Smith%20%282023%29%20draft.pdf"' in doc
    assert 'href="sources/Smith%20%282023%29%20draft.pdf#page=1"' in doc
    assert 'href="sources/Smith%20%282023%29%20draft.pdf#page=3"' in doc
    assert "p. 12 (PDF p. 1)" in doc
    assert "p. 14 (PDF p. 3)" in doc
    assert "Peak traffic dropped by 18 percent across the inner cordon." in doc
    assert "Harvard (Cite Them Right, UK)" in doc
    assert "URB7010-1" in doc
    assert "1,840" in doc


@pytest.mark.parametrize(
    "unsafe_href",
    [
        "",
        "   ",
        ".pdf",
        "sources/paper.html",
        "sources/paper.docx",
        "javascript:alert(1)",
        "JAVASCRIPT:alert(1).pdf",
        "data:text/html,<script>alert(1)</script>.pdf",
        "file:///etc/passwd",
        "file:///Users/student/paper.pdf",
        "https://example.com/paper.pdf",
        "http://example.com/paper.pdf",
        "//example.com/paper.pdf",
        "../escape.pdf",
        "sources/../../escape.pdf",
        "/Users/student/Documents/paper.pdf",
        "/etc/passwd.pdf",
        "~/paper.pdf",
        "C:\\Users\\student\\paper.pdf",
        "C:/Users/student/paper.pdf",
        "sources\\smith-2023.pdf",
        "sources/.hidden/paper.pdf",
        ".secret.pdf",
        "sources/paper.pdf?x=1",
        "sources/paper.pdf#page=2",
        "sources/%2e%2e/escape.pdf",
        "sources/%2f/escape.pdf",
        "sources/%5c/escape.pdf",
        "sources/paper\u202e.pdf",
        "sources/paper\x00.pdf",
        "sources/paper\n.pdf",
        'sources/paper.pdf" onclick="alert(1)',
        "sources/a:stream.pdf",
        "sources//double.pdf",
        "sources/./dot.pdf",
    ],
)
def test_validate_relative_pdf_href_rejects_unsafe_paths(unsafe_href: str) -> None:
    from essay_ui import (
        EvidenceMapEntry,
        EvidenceMapPageRef,
        build_evidence_map_html,
        validate_relative_pdf_href,
    )

    assert validate_relative_pdf_href(unsafe_href) is None

    rendered = build_evidence_map_html(
        essay_title="Safety Check",
        essay_id="MOD1001-1",
        referencing_style_label="Harvard (Cite Them Right, UK)",
        compiled_at="2026-04-12T10:30:00+00:00",
        entries=(
            EvidenceMapEntry(
                source_id="S1",
                formatted_reference="Smith, J. (2023) Test.",
                local_pdf_path=unsafe_href,
                cited_pages=(EvidenceMapPageRef(printed_page="1", pdf_page=1),),
            ),
        ),
    )
    assert "<a " not in rendered
    assert "href=" not in rendered
    assert "<script" not in rendered.lower()
    assert _INLINE_EVENT_HANDLER_RE.search(rendered) is None
    assert "/Users/" not in rendered


def test_build_evidence_map_html_escapes_xss_and_strips_bidi_and_controls() -> None:
    from essay_ui import (
        EvidenceMapEntry,
        EvidenceMapExcerpt,
        EvidenceMapPageRef,
        build_evidence_map_html,
    )

    xss_title = '</title><script>alert("xss")</script> " onclick="evil()\u202e\x07'
    xss_ref = 'Smith & <img src=x onerror=alert(1)> "quote" \u2066\u202e\u2069\x1b'
    xss_excerpt = "<svg onload=alert(1)> \" onclick=\"boom() ' onmouseover='x"
    xss_quote = "</style><script>evil()</script>\u200f\u061c"

    doc = build_evidence_map_html(
        essay_title=xss_title,
        essay_id='URB7010-1" onclick="x',
        referencing_style_label="<script>style</script>",
        compiled_at="2026-04-12\u202e<script>",
        essay_question="<img src=x onerror=alert(2)>",
        entries=(
            EvidenceMapEntry(
                source_id='S1" onclick="bad',
                title="<script>t</script>",
                short_citation="Smith\u202e (2023)",
                formatted_reference=xss_ref,
                local_pdf_path="javascript:alert(1)",
                cited_pages=(
                    EvidenceMapPageRef(printed_page='12" onclick="x', pdf_page=True),  # type: ignore[arg-type]
                    EvidenceMapPageRef(printed_page="13", pdf_page=0),
                    EvidenceMapPageRef(printed_page="14", pdf_page=-2),
                ),
                excerpts=(
                    EvidenceMapExcerpt(
                        text=xss_excerpt,
                        section_heading="<script>sec</script>",
                        page="12\u202e",
                        pdf_page=None,
                    ),
                ),
                quotes=(xss_quote,),
            ),
        ),
    )

    assert "<script" not in doc.lower()
    assert "<svg" not in doc.lower()
    assert "<img" not in doc.lower()
    assert _INLINE_EVENT_HANDLER_RE.search(doc) is None
    assert doc.lower().count("<title>") == 1
    assert doc.lower().count("</title>") == 1
    assert doc.lower().count("</style>") == 1
    assert "href=" not in doc
    for ch in _BIDI_CHARS:
        assert ch not in doc
    for ctrl in ("\x00", "\x07", "\x1b", "\x7f"):
        assert ctrl not in doc
    assert "&lt;script&gt;" in doc
    assert "&quot;" in doc


def test_build_evidence_map_html_empty_entries_renders_clean_state() -> None:
    from essay_ui import NON_SUBMISSION_NOTICE, build_evidence_map_html

    doc = build_evidence_map_html(
        essay_title="Empty Map",
        essay_id="MOD1002-1",
        referencing_style_label="APA 7th Edition",
        compiled_at="2026-04-12T10:30:00+00:00",
        entries=(),
    )
    assert NON_SUBMISSION_NOTICE in doc
    assert "No cited sources" in doc
    assert "<script" not in doc.lower()


def test_compile_result_backward_compatible_default_evidence_map_path(tmp_path: Path) -> None:
    res = CompileResult(
        docx_path=tmp_path / "URB7010-final.docx",
        docx_sha256="a" * 64,
        findings_path=tmp_path / "URB7010-findings.docx",
        comments_path=tmp_path / "URB7010-comments.docx",
        provenance_path=tmp_path / "URB7010-provenance.json",
        ir_sha256="b" * 64,
    )
    assert res.evidence_map_path is None
    assert "evidence_map_path" not in res.to_dict()


def test_compile_deliverables_writes_private_evidence_map_and_keeps_submission_clean(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, seq_id, folder, store = _setup_ready_sequence(tmp_path, monkeypatch)

    compiled = compile_deliverables(seq_id, store=store)
    expected_map = folder / "URB7010-evidence-map.html"
    assert compiled.evidence_map_path == expected_map
    assert expected_map.is_file()
    assert compiled.to_dict()["evidence_map_path"] == str(expected_map)

    html_text = expected_map.read_text(encoding="utf-8")
    assert "For your own checking — do not submit" in html_text
    assert (
        '<meta http-equiv="Content-Security-Policy" '
        "content=\"default-src 'none'; style-src 'unsafe-inline'; "
        "base-uri 'none'; form-action 'none';\">" in html_text
    )
    assert "<script" not in html_text.lower()
    assert _INLINE_EVENT_HANDLER_RE.search(html_text) is None

    # Relative local PDF links and printed -> physical PDF page links (#page=1, #page=3, #page=2, #page=3)
    assert 'href="sources/smith-2023.pdf"' in html_text
    assert 'href="sources/smith-2023.pdf#page=1"' in html_text
    assert 'href="sources/smith-2023.pdf#page=3"' in html_text
    assert 'href="sources/jones-2024.pdf"' in html_text
    assert 'href="sources/jones-2024.pdf#page=2"' in html_text
    assert 'href="sources/jones-2024.pdf#page=3"' in html_text
    assert "City road charges cut peak car queues fast after launch" in html_text
    assert "Peak traffic dropped by 18 percent across the inner cordon." in html_text

    # Zero host path leakage
    assert "/Users/" not in html_text
    assert str(tmp_path) not in html_text
    assert str(root) not in html_text
    assert str(Path.home()) not in html_text

    # Clean-submission invariants: final.docx untouched, .html excluded from deliverables and handoff
    final_text = _docx_all_text(compiled.docx_path)
    assert "For your own checking" not in final_text
    assert "evidence-map.html" not in final_text
    assert "sources/smith-2023.pdf" not in final_text
    assert "<html" not in final_text.lower()
    assert "Smith, 2023" in final_text

    assert DELIVERABLE_SUFFIXES == frozenset({".docx", ".zip"})
    assert ".html" not in DELIVERABLE_SUFFIXES
    assert is_recorded_compiled_deliverable(folder, compiled.docx_path.name, compiled.docx_path)
    assert not is_recorded_compiled_deliverable(folder, expected_map.name, expected_map)

    recorded = store.load_compiled_deliverables(compiled.ir_sha256)
    assert "evidence_map_path" not in recorded
    assert all(not str(v).endswith(".html") for v in recorded.values())

    handoff_dir = tmp_path / "Documents" / "Essay Bot"
    handoff_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("ESSAY_WRITER_MAC_DIR", str(handoff_dir))
    refused = copy_deliverable_to_mac(expected_map, mac_dir=handoff_dir)
    assert refused["ok"] is False


def test_essay_compile_mcp_exposes_evidence_map_path_and_excludes_from_documents_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _root, seq_id, folder, _store = _setup_ready_sequence(
        tmp_path, monkeypatch, module="URB7012", number=1
    )
    handoff_dir = tmp_path / "Documents" / "Essay Bot"
    handoff_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("ESSAY_WRITER_MAC_DIR", str(handoff_dir))

    res = dispatch_writer_tool(
        "essay_compile",
        {
            "action": "compile",
            "essay_id": seq_id,
            "copy_to_documents": True,
            "documents_dir": str(handoff_dir),
        },
    )
    assert res.is_error is False
    sc = res.structured_content
    assert sc is not None
    expected_map = folder / "URB7012-evidence-map.html"
    assert expected_map.is_file()
    assert sc["data"]["evidence_map_path"] == str(expected_map)
    assert sc["data"]["deliverables"]["evidence_map_path"] == str(expected_map)

    copied = sc["data"]["copied_to_documents"]
    assert len(copied) >= 3
    assert all(item["ok"] is True for item in copied)
    copied_files = [p.name for p in handoff_dir.rglob("*") if p.is_file()]
    assert not any(name.endswith(".html") for name in copied_files)


def test_compile_deliverables_refuses_symlinked_evidence_map_target(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _root, seq_id, folder, store = _setup_ready_sequence(
        tmp_path, monkeypatch, module="URB7013", number=1
    )
    outside = tmp_path / "outside-secret.txt"
    outside.write_text("DO_NOT_OVERWRITE", encoding="utf-8")
    target_link = folder / "URB7013-evidence-map.html"
    os.symlink(outside, target_link)

    with pytest.raises(CompileError) as exc_info:
        compile_deliverables(seq_id, store=store)
    assert exc_info.value.code == "symlink-refused"
    assert outside.read_text(encoding="utf-8") == "DO_NOT_OVERWRITE"


def test_compile_deliverables_refuses_symlinked_cited_pdf(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _root, seq_id, folder, store = _setup_ready_sequence(
        tmp_path, monkeypatch, module="URB7014", number=1
    )
    pdf_path = folder / "sources" / "smith-2023.pdf"
    outside_pdf = tmp_path / "outside-smith.pdf"
    outside_pdf.write_bytes(pdf_path.read_bytes())
    pdf_path.unlink()
    os.symlink(outside_pdf, pdf_path)

    with pytest.raises(CompileError):
        compile_deliverables(seq_id, store=store)
    assert not (folder / "URB7014-evidence-map.html").exists()


def test_evidence_map_pdf_resolution_refuses_symlinks_tampered_retracted_and_escapes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_writer.engine.compiler import resolve_verified_relative_pdf_path

    _root, seq_id, folder, _store = _setup_ready_sequence(
        tmp_path, monkeypatch, module="URB7015", number=1
    )
    valid_pdf = folder / "sources" / "smith-2023.pdf"
    valid_sha = hashlib.sha256(valid_pdf.read_bytes()).hexdigest()

    # Valid verified PDF inside sequence folder
    valid_rec = EvidenceRecord(
        source_id="S1",
        title="Valid",
        authors=("Smith, J.",),
        year="2023",
        locator="sources/smith-2023.pdf",
        file_sha256=valid_sha,
    )
    assert (
        resolve_verified_relative_pdf_path(seq_id, valid_rec, seq_dir=folder)
        == "sources/smith-2023.pdf"
    )

    # Retracted source refused
    retracted_rec = EvidenceRecord(
        source_id="S2",
        title="Retracted",
        authors=("Smith, J.",),
        year="2023",
        locator="sources/smith-2023.pdf",
        file_sha256=valid_sha,
        retracted=True,
    )
    assert resolve_verified_relative_pdf_path(seq_id, retracted_rec, seq_dir=folder) is None

    # Tampered SHA-256 refused
    tampered_rec = EvidenceRecord(
        source_id="S3",
        title="Tampered",
        authors=("Smith, J.",),
        year="2023",
        locator="sources/smith-2023.pdf",
        file_sha256="0" * 64,
    )
    assert resolve_verified_relative_pdf_path(seq_id, tampered_rec, seq_dir=folder) is None

    # Escaping locator refused
    escape_rec = EvidenceRecord(
        source_id="S4",
        title="Escape",
        authors=("Smith, J.",),
        year="2023",
        locator="../escape.pdf",
    )
    assert resolve_verified_relative_pdf_path(seq_id, escape_rec, seq_dir=folder) is None

    # Symlinked PDF inside sequence folder refused
    outside_pdf = tmp_path / "outside.pdf"
    outside_pdf.write_bytes(valid_pdf.read_bytes())
    sym_pdf = folder / "sources" / "linked.pdf"
    os.symlink(outside_pdf, sym_pdf)
    sym_rec = EvidenceRecord(
        source_id="S5",
        title="Symlinked",
        authors=("Smith, J.",),
        year="2023",
        locator="sources/linked.pdf",
        file_sha256=valid_sha,
    )
    assert resolve_verified_relative_pdf_path(seq_id, sym_rec, seq_dir=folder) is None

    # Symlinked parent directory inside sequence folder refused
    outside_dir = tmp_path / "outside_dir"
    outside_dir.mkdir()
    (outside_dir / "paper.pdf").write_bytes(valid_pdf.read_bytes())
    sym_dir = folder / "linked_dir"
    os.symlink(outside_dir, sym_dir, target_is_directory=True)
    sym_dir_rec = EvidenceRecord(
        source_id="S6",
        title="Symlinked Dir",
        authors=("Smith, J.",),
        year="2023",
        locator="linked_dir/paper.pdf",
        file_sha256=valid_sha,
    )
    assert resolve_verified_relative_pdf_path(seq_id, sym_dir_rec, seq_dir=folder) is None

    # Non-PDF magic disguised with .pdf extension refused
    fake_pdf = folder / "sources" / "fake.pdf"
    fake_bytes = b"<html><script>alert(1)</script></html>"
    fake_pdf.write_bytes(fake_bytes)
    fake_rec = EvidenceRecord(
        source_id="S7",
        title="Fake PDF",
        authors=("Smith, J.",),
        year="2023",
        locator="sources/fake.pdf",
        file_sha256=hashlib.sha256(fake_bytes).hexdigest(),
    )
    assert resolve_verified_relative_pdf_path(seq_id, fake_rec, seq_dir=folder) is None


def test_validate_relative_pdf_href_rejects_non_string_and_supports_page_range_links() -> None:
    from essay_ui import (
        EvidenceMapEntry,
        EvidenceMapPageRef,
        build_evidence_map_html,
        validate_relative_pdf_href,
    )

    assert validate_relative_pdf_href(None) is None
    assert validate_relative_pdf_href(123) is None
    assert validate_relative_pdf_href(["sources/a.pdf"]) is None
    assert validate_relative_pdf_href("sources/a.pdf") == "sources/a.pdf"

    doc = build_evidence_map_html(
        essay_title="Range Check",
        essay_id="MOD1003-1",
        referencing_style_label="APA 7th Edition",
        compiled_at="2026-04-12T10:30:00+00:00",
        entries=(
            EvidenceMapEntry(
                source_id="S1",
                formatted_reference="Smith, J. (2023). Test.",
                local_pdf_path="sources/smith-2023.pdf",
                cited_pages=(
                    EvidenceMapPageRef(printed_page="12-14", pdf_page=1),
                    EvidenceMapPageRef(printed_page="1", pdf_page=1),
                ),
            ),
        ),
    )
    assert 'href="sources/smith-2023.pdf#page=1"' in doc
    assert "pp. 12-14 (PDF p. 1)" in doc
    assert ">p. 1</a>" in doc


def test_existing_archived_sequence_without_evidence_map_previews_cleanly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _root, seq_id, folder, store = _setup_ready_sequence(
        tmp_path, monkeypatch, module="URB7016", number=1
    )
    compiled = compile_deliverables(seq_id, store=store)
    assert compiled.evidence_map_path is not None
    # Simulate an older compiled/archived version that predated <module>-evidence-map.html
    compiled.evidence_map_path.unlink()
    assert not (folder / "URB7016-evidence-map.html").exists()

    preview = dispatch_writer_tool("essay_compile", {"action": "preview", "essay_id": seq_id})
    assert preview.is_error is False
    sc = preview.structured_content
    assert sc is not None
    assert sc["data"]["compiled"] is True
    assert sc["data"]["version_archived"] is True
    assert "evidence_map_path" not in sc["data"]["compiled_deliverables"]


def test_resolve_verified_relative_pdf_path_rejects_control_bidi_and_outside_root_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from essay_writer.engine.compiler import resolve_verified_relative_pdf_path

    _root, seq_id, folder, _store = _setup_ready_sequence(
        tmp_path, monkeypatch, module="URB7017", number=1
    )
    valid_pdf = folder / "sources" / "smith-2023.pdf"
    valid_bytes = valid_pdf.read_bytes()
    valid_sha = hashlib.sha256(valid_bytes).hexdigest()

    valid_rec = EvidenceRecord(
        source_id="S1",
        title="Valid",
        authors=("Smith, J.",),
        year="2023",
        locator="sources/smith-2023.pdf",
        file_sha256=valid_sha,
    )
    assert (
        resolve_verified_relative_pdf_path(seq_id, valid_rec, seq_dir=folder)
        == "sources/smith-2023.pdf"
    )

    outside_pdf = tmp_path / "outside.pdf"
    outside_pdf.write_bytes(valid_bytes)

    bidi_name = "smith-\u202e2023.pdf"
    bidi_pdf = folder / "sources" / bidi_name
    bidi_pdf.write_bytes(valid_bytes)

    bad_locators = (
        str(outside_pdf),
        "~/outside.pdf",
        "sources\\smith-2023.pdf",
        "sources/smith-2023.pdf#page=1",
        "sources/smith-2023.pdf?raw=1",
        "sources/smith-2023.pdf\x00.pdf",
        "sources/../sources/smith-2023.pdf",
        "sources/.hidden.pdf",
        f"sources/{bidi_name}",
        "sources/ctrl\x1fname.pdf",
        "https://example.com/smith.pdf",
    )
    for bad_locator in bad_locators:
        rec = EvidenceRecord(
            source_id="S9",
            title="Unsafe",
            authors=("Smith, J.",),
            year="2023",
            locator=bad_locator,
            file_sha256=valid_sha,
        )
        assert resolve_verified_relative_pdf_path(seq_id, rec, seq_dir=folder) is None

    sym_seq_dir = tmp_path / "linked-seq"
    os.symlink(folder, sym_seq_dir, target_is_directory=True)
    assert resolve_verified_relative_pdf_path(seq_id, valid_rec, seq_dir=sym_seq_dir) is None
