"""Tests for the standalone no-essay camp_cite MCP tool."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest
from docx import Document
from mcp import types

import essay_writer.research.resolvers as resolvers_mod
import essay_writer.research.safe_url as safe_url_mod
from essay_writer.mcp.schemas import REVIEWER_TOOL_SPECS, WRITER_TOOL_NAMES, WRITER_TOOL_SPECS
from essay_writer.mcp.server_vnext import dispatch_reviewer_tool, dispatch_writer_tool


def _json_type_matches(value: Any, schema_type: str | list[str]) -> bool:
    if isinstance(schema_type, list):
        return any(_json_type_matches(value, t) for t in schema_type)
    if schema_type == "null":
        return value is None
    if schema_type == "boolean":
        return isinstance(value, bool)
    if schema_type == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if schema_type == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if schema_type == "string":
        return isinstance(value, str)
    if schema_type == "array":
        return isinstance(value, list)
    if schema_type == "object":
        return isinstance(value, dict)
    return False


def _camp_cite_spec() -> types.Tool:
    for spec in WRITER_TOOL_SPECS:
        if spec.name == "camp_cite":
            return spec
    raise AssertionError("camp_cite tool spec not registered in WRITER_TOOL_SPECS")


def _assert_conforms(result: types.CallToolResult) -> dict[str, Any]:
    spec = _camp_cite_spec()
    dumped = result.model_dump(by_alias=True, exclude_none=False)
    assert isinstance(dumped["content"], list) and dumped["content"]
    assert dumped["content"][0]["type"] == "text"
    assert isinstance(dumped["content"][0]["text"], str) and dumped["content"][0]["text"].strip()
    structured = dumped["structuredContent"]
    assert isinstance(structured, dict)
    schema = spec.output_schema
    assert isinstance(schema, dict)
    for req in schema.get("required", []):
        assert req in structured
    props = schema.get("properties", {})
    for key, val in structured.items():
        if key in props and "type" in props[key]:
            assert _json_type_matches(val, props[key]["type"]), (key, val, props[key]["type"])
    return structured


def _setup_workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    ws = tmp_path / "ws"
    ws.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("ESSAY_WRITER_ROOT", str(ws))
    return ws


def _make_clean_harvard_docx(path: Path) -> Path:
    doc = Document()
    doc.add_paragraph("Urban policy shifts quickly (Smith, 2023).")
    doc.add_heading("References", level=1)
    p = doc.add_paragraph()
    p.add_run("Smith, A. (2023) 'Urban policy', ")
    r = p.add_run("Policy Studies")
    r.italic = True
    p.add_run(", 14(2), pp. 10-20.")
    doc.save(str(path))
    return path


def test_camp_cite_registered_on_writer_only_and_lists_styles(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setup_workspace(tmp_path, monkeypatch)
    assert "camp_cite" in WRITER_TOOL_NAMES
    assert all(spec.name != "camp_cite" for spec in REVIEWER_TOOL_SPECS)

    # Reviewer seat remains physically isolated
    rev_res = dispatch_reviewer_tool("camp_cite", {"action": "styles"})
    assert rev_res.is_error is True
    assert rev_res.structured_content is not None
    assert rev_res.structured_content["error_code"] == "writer-seat-only"

    # styles action works with zero essay_id and zero project setup
    res = dispatch_writer_tool("camp_cite", {"action": "styles"})
    sc = _assert_conforms(res)
    assert sc["ok"] is True
    assert sc["essay_id"] is None
    styles = sc["data"]["styles"]
    ids = {s["style_id"]: s["display_name"] for s in styles}
    assert ids["harvard_ctr"] == "Harvard (Cite Them Right, UK)"
    assert ids["apa7"] == "APA 7th Edition"


def test_camp_cite_generate_offline_by_default_and_no_essay_required(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = _setup_workspace(tmp_path, monkeypatch)

    def _forbid_network(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("Network must not be called when allow_online_lookup is False")

    monkeypatch.setattr(safe_url_mod, "open_url", _forbid_network)
    monkeypatch.setattr(resolvers_mod, "crossref_doi_lookup", _forbid_network)
    monkeypatch.setattr(resolvers_mod, "crossref_lookup", _forbid_network)
    monkeypatch.setattr(resolvers_mod, "openalex_lookup", _forbid_network)

    out_docx = ws / "standalone-refs.docx"
    res = dispatch_writer_tool(
        "camp_cite",
        {
            "action": "generate",
            "style_id": "apa7",
            "sources": [
                {
                    "source_type": "journal_article",
                    "authors": ["Smith, Ada", "Jones, Ben"],
                    "year": "2023",
                    "title": "Urban Congestion Pricing",
                    "journal": "Transport Policy",
                    "volume": "128",
                    "issue": "2",
                    "pages": "12-28",
                    "doi": "10.1000/example.s1",
                },
                "10.1000/offline-only",
            ],
            "output_docx": str(out_docx),
        },
    )
    sc = _assert_conforms(res)
    assert sc["ok"] is True
    assert sc["essay_id"] is None
    assert sc["data"]["style_id"] == "apa7"
    assert sc["data"]["style_display_name"] == "APA 7th Edition"
    assert sc["data"]["used_online_lookup"] is False
    assert sc["data"]["output_docx"] == str(out_docx)
    assert out_docx.is_file()
    assert sc["data"]["before_you_submit"]
    assert all("[missing" not in e["text"].casefold() for e in sc["data"]["entries"])


def test_camp_cite_generate_opt_in_online_lookup_sends_only_metadata(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setup_workspace(tmp_path, monkeypatch)
    doi_calls: list[str] = []
    query_calls: list[tuple[str, Any, Any]] = []

    def _fake_doi(doi: str) -> dict[str, Any] | None:
        doi_calls.append(doi)
        if doi == "10.1000/meta-only":
            return {
                "title": "Clean Transit Outcomes",
                "authors": ["Patel, Maya"],
                "year": "2024",
                "container": "Energy Policy",
                "volume": "45",
                "issue": "1",
                "pages": "10-20",
                "doi": "10.1000/meta-only",
                "source_type": "journal_article",
            }
        return None

    def _fake_query(
        query: str, *, fetch: Any = None, year: Any = None, author: Any = None
    ) -> dict[str, Any] | None:
        del fetch
        query_calls.append((query, year, author))
        return {
            "title": "Electric Bus Networks",
            "authors": ["Chen, Li"],
            "year": "2022",
            "container": "Transport Research",
            "volume": "99",
            "pages": "5-18",
            "source_type": "journal_article",
        }

    monkeypatch.setattr(resolvers_mod, "crossref_doi_lookup", _fake_doi)
    monkeypatch.setattr(resolvers_mod, "crossref_lookup", _fake_query)
    monkeypatch.setattr(resolvers_mod, "openalex_lookup", lambda *_a, **_kw: None)

    res = dispatch_writer_tool(
        "camp_cite",
        {
            "action": "generate",
            "style_id": "harvard",
            "allow_online_lookup": True,
            "sources": [
                "10.1000/meta-only",
                {"title": "Electric Bus Networks", "year": "2022"},
            ],
        },
    )
    sc = _assert_conforms(res)
    assert sc["ok"] is True
    assert sc["data"]["used_online_lookup"] is True
    assert doi_calls == ["10.1000/meta-only"]
    assert query_calls == [("Electric Bus Networks", 2022, None)]
    refs_text = "\n".join(e["text"] for e in sc["data"]["entries"])
    assert "Patel, M." in refs_text
    assert "Chen, L." in refs_text


def test_camp_cite_check_docx_and_text_without_essay_setup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = _setup_workspace(tmp_path, monkeypatch)
    clean_doc = _make_clean_harvard_docx(ws / "clean.docx")

    res_ok = dispatch_writer_tool(
        "camp_cite",
        {"action": "check", "style_id": "harvard_ctr", "file_path": str(clean_doc)},
    )
    sc_ok = _assert_conforms(res_ok)
    assert sc_ok["ok"] is True
    assert sc_ok["data"]["verdict"] == "ready"
    assert sc_ok["data"]["coverage"]["pdf_page_checks_run"] is False

    # Plain text check catching APA defects
    res_txt = dispatch_writer_tool(
        "camp_cite",
        {
            "action": "check",
            "style_id": "apa7",
            "body": "Evidence shows change (Smith and Jones, 2023).",
            "references": "Smith, A. & Jones, B. (2023). Change. Available at: https://example.org/x.",
        },
    )
    sc_txt = _assert_conforms(res_txt)
    assert sc_txt["ok"] is True
    assert sc_txt["data"]["verdict"] == "needs_input"
    issue_codes = {i["code"] for i in sc_txt["data"]["issues"]}
    assert "intext-and-in-apa-parenthetical" in issue_codes
    assert "ref-available-at-in-apa" in issue_codes

    # Legacy .doc returns refused cleanly
    legacy = ws / "old.doc"
    legacy.write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 64)
    res_legacy = dispatch_writer_tool(
        "camp_cite",
        {"action": "check", "style_id": "harvard_ctr", "file_path": str(legacy)},
    )
    sc_legacy = _assert_conforms(res_legacy)
    assert sc_legacy["ok"] is False
    assert sc_legacy["error_code"] == "legacy-doc"
    assert sc_legacy["data"]["verdict"] == "refused"


def test_camp_cite_refuses_symlinks_traversal_secrets_and_repo_writes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = _setup_workspace(tmp_path, monkeypatch)
    real_doc = _make_clean_harvard_docx(ws / "real.docx")

    # 1. Symlink input refusal
    link_in = ws / "link.docx"
    os.symlink(real_doc, link_in)
    res_sym_in = dispatch_writer_tool(
        "camp_cite",
        {"action": "check", "style_id": "harvard_ctr", "file_path": str(link_in)},
    )
    assert res_sym_in.is_error is True
    assert res_sym_in.structured_content is not None
    assert res_sym_in.structured_content["error_code"] == "symlink-refused"

    # 2. Traversal input refusal
    res_trav = dispatch_writer_tool(
        "camp_cite",
        {"action": "check", "style_id": "harvard_ctr", "file_path": str(ws / ".." / "real.docx")},
    )
    assert res_trav.is_error is True
    assert res_trav.structured_content is not None
    assert res_trav.structured_content["error_code"] == "invalid-input"

    # 3. Symlink output refusal
    link_dir = ws / "linked_dir"
    real_dir = ws / "real_dir"
    real_dir.mkdir()
    os.symlink(real_dir, link_dir)
    res_sym_out = dispatch_writer_tool(
        "camp_cite",
        {
            "action": "generate",
            "style_id": "apa7",
            "sources": [{"title": "Test Book", "authors": ["Smith, A."], "year": "2023"}],
            "output_docx": str(link_dir / "out.docx"),
        },
    )
    assert res_sym_out.is_error is True
    assert res_sym_out.structured_content is not None
    assert res_sym_out.structured_content["error_code"] == "symlink-refused"

    # 4. Repo-write refusal on output_docx
    repo_root = Path(__file__).resolve().parents[1]
    res_repo = dispatch_writer_tool(
        "camp_cite",
        {
            "action": "generate",
            "style_id": "apa7",
            "sources": [{"title": "Test Book", "authors": ["Smith, A."], "year": "2023"}],
            "output_docx": str(repo_root / "should-never-write.docx"),
        },
    )
    assert res_repo.is_error is True
    assert res_repo.structured_content is not None
    assert res_repo.structured_content["error_code"] == "repo-write-refused"
    assert not (repo_root / "should-never-write.docx").exists()

    # 5. Hidden dot-file refusal on check
    hidden_doc = ws / ".secret.docx"
    _make_clean_harvard_docx(hidden_doc)
    res_hidden = dispatch_writer_tool(
        "camp_cite",
        {"action": "check", "style_id": "harvard_ctr", "file_path": str(hidden_doc)},
    )
    assert res_hidden.is_error is True
    assert res_hidden.structured_content is not None
    assert res_hidden.structured_content["error_code"] == "invalid-input"
