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
from essay_writer.mcp.tool_camp_cite import MAX_CAMP_CITE_SOURCES, MAX_ONLINE_LOOKUPS
from essay_writer.prompt_loader import UNTRUSTED_FENCE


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
    path.parent.mkdir(parents=True, exist_ok=True)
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

    # Reviewer connection remains physically isolated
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


def test_camp_cite_generate_offline_by_default_and_confined_output_docx(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = _setup_workspace(tmp_path, monkeypatch)

    def _forbid_network(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("Network must not be called when allow_online_lookup is False")

    monkeypatch.setattr(safe_url_mod, "open_url", _forbid_network)
    monkeypatch.setattr(resolvers_mod, "crossref_doi_lookup", _forbid_network)
    monkeypatch.setattr(resolvers_mod, "crossref_lookup", _forbid_network)
    monkeypatch.setattr(resolvers_mod, "openalex_lookup", _forbid_network)

    # 1. Explicit path inside <workspace>/camp-cite/ succeeds
    out_docx = ws / "camp-cite" / "standalone-refs.docx"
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
    assert "untrusted" not in sc["data"]
    assert Path(sc["data"]["output_docx"]).resolve() == out_docx.resolve()
    assert out_docx.is_file()
    assert sc["data"]["before_you_submit"]
    assert all("[missing" not in e["text"].casefold() for e in sc["data"]["entries"])

    # 2. Relative filename confines cleanly under <workspace>/camp-cite/refs.docx
    res_rel = dispatch_writer_tool(
        "camp_cite",
        {
            "action": "generate",
            "style_id": "harvard_ctr",
            "sources": [{"title": "Clean Transit", "authors": ["Smith, A."], "year": "2023"}],
            "output_docx": "refs.docx",
        },
    )
    sc_rel = _assert_conforms(res_rel)
    assert sc_rel["ok"] is True
    expected_rel = (ws / "camp-cite" / "refs.docx").resolve()
    assert Path(sc_rel["data"]["output_docx"]).resolve() == expected_rel
    assert expected_rel.is_file()


def test_camp_cite_generate_opt_in_online_lookup_sends_only_metadata_and_sets_untrusted_fence(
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
    assert sc["data"]["untrusted"] is True
    assert sc["data"]["untrusted_notice"] == UNTRUSTED_FENCE
    assert doi_calls == ["10.1000/meta-only"]
    assert query_calls == [("Electric Bus Networks", 2022, None)]
    refs_text = "\n".join(e["text"] for e in sc["data"]["entries"])
    assert "Patel, M." in refs_text
    assert "Chen, L." in refs_text


def test_camp_cite_enforces_source_limit_and_online_lookup_budget(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setup_workspace(tmp_path, monkeypatch)

    # Oversized sources list (> MAX_CAMP_CITE_SOURCES) is refused cleanly
    too_many = [{"title": f"Work {i}", "year": "2023"} for i in range(MAX_CAMP_CITE_SOURCES + 1)]
    res_over = dispatch_writer_tool(
        "camp_cite",
        {"action": "generate", "style_id": "apa7", "sources": too_many},
    )
    assert res_over.is_error is True
    assert res_over.structured_content is not None
    assert res_over.structured_content["error_code"] == "invalid-input"

    # Outbound registry lookup budget caps at MAX_ONLINE_LOOKUPS per call
    lookup_count = 0

    def _counting_doi(doi: str) -> dict[str, Any] | None:
        nonlocal lookup_count
        lookup_count += 1
        return {
            "title": f"Resolved {doi}",
            "authors": [f"Author{lookup_count}, Ada"],
            "year": "2023",
            "doi": doi,
            "source_type": "journal_article",
        }

    monkeypatch.setattr(resolvers_mod, "crossref_doi_lookup", _counting_doi)
    monkeypatch.setattr(resolvers_mod, "doi_org_lookup", lambda _d: None)

    doi_batch = [f"10.1000/item-{i}" for i in range(MAX_ONLINE_LOOKUPS + 10)]
    res_cap = dispatch_writer_tool(
        "camp_cite",
        {
            "action": "generate",
            "style_id": "apa7",
            "allow_online_lookup": True,
            "sources": doi_batch,
        },
    )
    sc_cap = _assert_conforms(res_cap)
    assert sc_cap["ok"] is True
    assert lookup_count == MAX_ONLINE_LOOKUPS
    assert any("limit reached" in w.casefold() for w in sc_cap["data"]["warnings"])
    assert sc_cap["data"]["untrusted"] is True
    assert sc_cap["data"]["untrusted_notice"] == UNTRUSTED_FENCE

    # On Crossref misses, TOTAL individual provider calls across Crossref + doi.org + OpenAlex <= MAX_ONLINE_LOOKUPS
    provider_calls = {"crossref_doi": 0, "doi_org": 0, "crossref_query": 0, "openalex": 0}

    def _miss_crossref_doi(_doi: str) -> None:
        provider_calls["crossref_doi"] += 1
        return None

    def _miss_doi_org(_doi: str) -> None:
        provider_calls["doi_org"] += 1
        return None

    def _miss_crossref_query(_q: str, **_kw: Any) -> None:
        provider_calls["crossref_query"] += 1
        return None

    def _miss_openalex(_q: str, **_kw: Any) -> None:
        provider_calls["openalex"] += 1
        return None

    monkeypatch.setattr(resolvers_mod, "crossref_doi_lookup", _miss_crossref_doi)
    monkeypatch.setattr(resolvers_mod, "doi_org_lookup", _miss_doi_org)
    monkeypatch.setattr(resolvers_mod, "crossref_lookup", _miss_crossref_query)
    monkeypatch.setattr(resolvers_mod, "openalex_lookup", _miss_openalex)

    mixed_batch = [
        *(f"10.1000/miss-{i}" for i in range(15)),
        *({"title": f"Missing Paper {i}"} for i in range(15)),
    ]
    res_miss = dispatch_writer_tool(
        "camp_cite",
        {
            "action": "generate",
            "style_id": "apa7",
            "allow_online_lookup": True,
            "sources": mixed_batch,
        },
    )
    sc_miss = _assert_conforms(res_miss)
    assert sc_miss["ok"] is True
    total_provider_calls = sum(provider_calls.values())
    assert total_provider_calls == MAX_ONLINE_LOOKUPS
    assert provider_calls["crossref_doi"] > 0 and provider_calls["doi_org"] > 0
    assert any("limit reached" in w.casefold() for w in sc_miss["data"]["warnings"])


def test_camp_cite_check_docx_text_untrusted_fence_and_no_text_path_bypass(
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
    assert sc_ok["data"]["untrusted"] is True
    assert sc_ok["data"]["untrusted_notice"] == UNTRUSTED_FENCE

    # Plain text check catching APA defects + untrusted fence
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
    assert sc_txt["data"]["untrusted"] is True
    assert sc_txt["data"]["untrusted_notice"] == UNTRUSTED_FENCE
    issue_codes = {i["code"] for i in sc_txt["data"]["issues"]}
    assert "intext-and-in-apa-parenthetical" in issue_codes
    assert "ref-available-at-in-apa" in issue_codes

    # Regression (CWE-22): passing a filesystem path via `text=` NEVER opens the file on disk!
    corrupt_doc = ws / "private.docx"
    corrupt_doc.write_bytes(b"not a zip archive")
    res_text_path = dispatch_writer_tool(
        "camp_cite",
        {"action": "check", "style_id": "apa7", "text": str(corrupt_doc)},
    )
    sc_text_path = _assert_conforms(res_text_path)
    assert sc_text_path["ok"] is True
    assert sc_text_path["data"]["verdict"] == "ready"
    assert sc_text_path["data"]["coverage"]["body_paragraphs_scanned"] == 1
    assert sc_text_path["data"]["coverage"]["references_scanned"] == 0
    assert sc_text_path["data"]["untrusted"] is True
    assert sc_text_path["data"]["untrusted_notice"] == UNTRUSTED_FENCE

    # Legacy .doc via file_path returns refused cleanly with untrusted fence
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
    assert sc_legacy["data"]["untrusted"] is True
    assert sc_legacy["data"]["untrusted_notice"] == UNTRUSTED_FENCE


def test_camp_cite_refuses_symlinks_traversal_secrets_repo_and_out_of_root_writes(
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

    # 3. Symlink output refusal inside camp-cite/
    camp_root = ws / "camp-cite"
    camp_root.mkdir(parents=True, exist_ok=True)
    real_dir = ws / "real_dir"
    real_dir.mkdir()
    link_dir = camp_root / "linked_dir"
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

    # 3b. Relative directory symlink INSIDE camp-cite/ refused (target not created)
    inside_real = camp_root / "inside_real"
    inside_real.mkdir()
    rel_dir_link = camp_root / "link_in"
    os.symlink(inside_real, rel_dir_link)
    res_rel_dir_sym = dispatch_writer_tool(
        "camp_cite",
        {
            "action": "generate",
            "style_id": "apa7",
            "sources": [{"title": "Test Book", "authors": ["Smith, A."], "year": "2023"}],
            "output_docx": "link_in/out.docx",
        },
    )
    assert res_rel_dir_sym.is_error is True
    assert res_rel_dir_sym.structured_content is not None
    assert res_rel_dir_sym.structured_content["error_code"] == "symlink-refused"
    assert not (inside_real / "out.docx").exists()

    # 3c. Relative file symlink INSIDE camp-cite/ refused (target not overwritten)
    inside_target = inside_real / "protected.docx"
    inside_target.write_bytes(b"PROTECTED_ORIGINAL")
    rel_file_link = camp_root / "link-file.docx"
    os.symlink(inside_target, rel_file_link)
    res_rel_file_sym = dispatch_writer_tool(
        "camp_cite",
        {
            "action": "generate",
            "style_id": "apa7",
            "sources": [{"title": "Test Book", "authors": ["Smith, A."], "year": "2023"}],
            "output_docx": "link-file.docx",
            "overwrite": True,
        },
    )
    assert res_rel_file_sym.is_error is True
    assert res_rel_file_sym.structured_content is not None
    assert res_rel_file_sym.structured_content["error_code"] == "symlink-refused"
    assert inside_target.read_bytes() == b"PROTECTED_ORIGINAL"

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

    # 5. Out-of-root arbitrary write refusal (~/Documents/Thesis.docx)
    outside_path = tmp_path / "Documents" / "Thesis.docx"
    outside_path.parent.mkdir(parents=True, exist_ok=True)
    res_outside = dispatch_writer_tool(
        "camp_cite",
        {
            "action": "generate",
            "style_id": "apa7",
            "sources": [{"title": "Test Book", "authors": ["Smith, A."], "year": "2023"}],
            "output_docx": str(outside_path),
        },
    )
    assert res_outside.is_error is True
    assert res_outside.structured_content is not None
    assert res_outside.structured_content["error_code"] == "invalid-input"
    assert not outside_path.exists()

    # 6. Archived essay / uploads / KB1 overwrite refusal inside workspace
    archived_final = ws / "Essay-writer" / "MOD1001" / "versions" / "1" / "MOD1001-final.docx"
    archived_final.parent.mkdir(parents=True, exist_ok=True)
    archived_final.write_bytes(b"ORIGINAL_ARCHIVED_CONTENT")
    for forbidden_out in (
        archived_final,
        ws / "uploads" / "MOD1001" / "out.docx",
        ws / "KB1" / "out.docx",
        ws / "root-level.docx",
    ):
        res_forb = dispatch_writer_tool(
            "camp_cite",
            {
                "action": "generate",
                "style_id": "apa7",
                "sources": [{"title": "Test Book", "authors": ["Smith, A."], "year": "2023"}],
                "output_docx": str(forbidden_out),
                "overwrite": True,
            },
        )
        assert res_forb.is_error is True, forbidden_out
        assert res_forb.structured_content is not None
        assert res_forb.structured_content["error_code"] == "invalid-input"
    assert archived_final.read_bytes() == b"ORIGINAL_ARCHIVED_CONTENT"

    # 7. Hidden dot-file refusal on check
    hidden_doc = ws / ".secret.docx"
    _make_clean_harvard_docx(hidden_doc)
    res_hidden = dispatch_writer_tool(
        "camp_cite",
        {"action": "check", "style_id": "harvard_ctr", "file_path": str(hidden_doc)},
    )
    assert res_hidden.is_error is True
    assert res_hidden.structured_content is not None
    assert res_hidden.structured_content["error_code"] == "invalid-input"


def test_camp_cite_convert_auto_naming_review_copy_text_and_untrusted_fence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = _setup_workspace(tmp_path, monkeypatch)

    def _forbid_network(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("Network must not be called when allow_online_lookup is False")

    monkeypatch.setattr(safe_url_mod, "open_url", _forbid_network)
    monkeypatch.setattr(resolvers_mod, "crossref_doi_lookup", _forbid_network)
    monkeypatch.setattr(resolvers_mod, "crossref_lookup", _forbid_network)
    monkeypatch.setattr(resolvers_mod, "openalex_lookup", _forbid_network)

    # 1. Clean .docx convert (verdict == "ready") auto-names <stem>-apa7.docx inside camp-cite/
    src_doc = _make_clean_harvard_docx(ws / "my-essay.docx")
    orig_bytes = src_doc.read_bytes()
    res_ready = dispatch_writer_tool(
        "camp_cite",
        {
            "action": "convert",
            "target_style": "apa7",
            "file_path": str(src_doc),
        },
    )
    sc_ready = _assert_conforms(res_ready)
    assert sc_ready["ok"] is True
    assert sc_ready["essay_id"] is None
    assert sc_ready["data"]["verdict"] == "ready"
    assert sc_ready["data"]["prose_words_changed"] == 0
    assert sc_ready["data"]["untrusted"] is True
    assert sc_ready["data"]["untrusted_notice"] == UNTRUSTED_FENCE
    out1 = Path(sc_ready["data"]["output_docx"])
    assert out1.name == "my-essay-apa7.docx"
    assert out1.parent.resolve() == (ws / "camp-cite").resolve()
    assert out1.is_file()
    assert src_doc.read_bytes() == orig_bytes

    # Repeat auto-named call produces non-colliding -2.docx without overwriting first output
    res_ready2 = dispatch_writer_tool(
        "camp_cite",
        {
            "action": "convert",
            "target_style": "apa7",
            "file_path": str(src_doc),
        },
    )
    sc_ready2 = _assert_conforms(res_ready2)
    assert sc_ready2["ok"] is True
    assert Path(sc_ready2["data"]["output_docx"]).name == "my-essay-apa7-2.docx"

    # 2. Needs-input .docx convert auto-names <stem>-harvard_ctr-review-copy.docx!
    apa_book_doc = ws / "book-draft.docx"
    d = Document()
    d.add_paragraph("Urban theory is established (Clark, 2020).")
    d.add_heading("References", level=1)
    p = d.add_paragraph()
    p.add_run("Clark, E. (2020). ")
    r = p.add_run("Urban economics")
    r.italic = True
    p.add_run(". Routledge.")
    d.save(str(apa_book_doc))

    res_review = dispatch_writer_tool(
        "camp_cite",
        {
            "action": "convert",
            "target_style": "harvard_ctr",
            "file_path": str(apa_book_doc),
        },
    )
    sc_review = _assert_conforms(res_review)
    assert sc_review["ok"] is True
    assert sc_review["data"]["verdict"] == "needs_input"
    assert sc_review["data"]["untrusted"] is True
    assert sc_review["data"]["untrusted_notice"] == UNTRUSTED_FENCE
    out_rev = Path(sc_review["data"]["output_docx"])
    assert out_rev.name == "book-draft-harvard_ctr-review-copy.docx"
    assert out_rev.parent.resolve() == (ws / "camp-cite").resolve()
    assert out_rev.is_file()

    # 3. Inline text convert + regression: text= NEVER opens a filesystem path!
    corrupt_doc = ws / "secret.docx"
    corrupt_doc.write_bytes(b"not a zip archive")
    res_txt_path = dispatch_writer_tool(
        "camp_cite",
        {"action": "convert", "target_style": "apa7", "text": str(corrupt_doc)},
    )
    sc_tp = _assert_conforms(res_txt_path)
    assert sc_tp["ok"] is False
    assert sc_tp["error_code"] == "empty-input"  # NOT corrupt-docx!
    assert sc_tp["data"]["verdict"] == "refused"
    assert sc_tp["data"]["untrusted"] is True
    assert sc_tp["data"]["untrusted_notice"] == UNTRUSTED_FENCE

    # 4. Refused .docx conversion writes ZERO files to camp-cite/
    legacy = ws / "legacy.doc"
    legacy.write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 64)
    before_files = set((ws / "camp-cite").iterdir())
    res_ref = dispatch_writer_tool(
        "camp_cite",
        {"action": "convert", "target_style": "apa7", "file_path": str(legacy)},
    )
    sc_ref = _assert_conforms(res_ref)
    assert sc_ref["ok"] is False
    assert sc_ref["error_code"] == "legacy-doc"
    assert sc_ref["data"]["verdict"] == "refused"
    assert sc_ref["data"]["untrusted"] is True
    assert sc_ref["data"]["untrusted_notice"] == UNTRUSTED_FENCE
    assert set((ws / "camp-cite").iterdir()) == before_files


def test_camp_cite_convert_confinement_symlinks_and_online_budget(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = _setup_workspace(tmp_path, monkeypatch)
    src_doc = _make_clean_harvard_docx(ws / "clean.docx")
    outside = tmp_path / "outside"
    outside.mkdir()

    # Relative symlink inside camp-cite/ refused BEFORE confine()
    camp_dir = ws / "camp-cite"
    camp_dir.mkdir(parents=True, exist_ok=True)
    rel_sym = camp_dir / "linkdir"
    os.symlink(outside, rel_sym)
    res_rel_sym = dispatch_writer_tool(
        "camp_cite",
        {
            "action": "convert",
            "target_style": "apa7",
            "file_path": str(src_doc),
            "output_docx": "linkdir/escape.docx",
        },
    )
    assert res_rel_sym.is_error is True
    assert res_rel_sym.structured_content is not None
    assert res_rel_sym.structured_content["error_code"] == "symlink-refused"
    assert not (outside / "escape.docx").exists()

    # Absolute symlink & outside-workspace & Essay-writer/ confinement refused
    abs_sym = tmp_path / "abs-sym.docx"
    os.symlink(outside / "escape2.docx", abs_sym)
    for bad_out, expected_code in (
        (str(abs_sym), "symlink-refused"),
        (str(outside / "direct.docx"), "invalid-input"),
        (str(ws / "Essay-writer" / "MOD1" / "out.docx"), "invalid-input"),
        (".hidden.docx", "invalid-input"),
        ("../escape.docx", "invalid-input"),
    ):
        res_bad = dispatch_writer_tool(
            "camp_cite",
            {
                "action": "convert",
                "target_style": "apa7",
                "file_path": str(src_doc),
                "output_docx": bad_out,
            },
        )
        assert res_bad.is_error is True, bad_out
        assert res_bad.structured_content is not None
        assert res_bad.structured_content["error_code"] == expected_code

    # Opt-in online lookup during convert enforces strict MAX_ONLINE_LOOKUPS provider-call cap
    calls = {"crossref_query": 0, "openalex": 0}

    def _miss_cr(_q: str, **_kw: Any) -> None:
        calls["crossref_query"] += 1
        return None

    def _miss_oa(_q: str, **_kw: Any) -> None:
        calls["openalex"] += 1
        return None

    monkeypatch.setattr(resolvers_mod, "crossref_lookup", _miss_cr)
    monkeypatch.setattr(resolvers_mod, "openalex_lookup", _miss_oa)
    monkeypatch.setattr(resolvers_mod, "crossref_doi_lookup", lambda _d: None)
    monkeypatch.setattr(resolvers_mod, "doi_org_lookup", lambda _d: None)

    many_books = "\n".join(
        f"Author{i}, A. (2020). Book number {i}. Publisher {i}." for i in range(25)
    )
    res_budget = dispatch_writer_tool(
        "camp_cite",
        {
            "action": "convert",
            "target_style": "harvard_ctr",
            "source_style": "apa7",
            "body": "Reference test (Author0, 2020).",
            "references": many_books,
            "allow_online_lookup": True,
        },
    )
    sc_budget = _assert_conforms(res_budget)
    assert sc_budget["ok"] is True
    assert sum(calls.values()) == MAX_ONLINE_LOOKUPS
    assert any(
        "limit reached" in item.casefold() for item in sc_budget["data"]["before_you_submit"]
    )
    assert sc_budget["data"]["untrusted"] is True
    assert sc_budget["data"]["untrusted_notice"] == UNTRUSTED_FENCE


def test_camp_cite_convert_refuses_malicious_rels_target_without_cwe209_leak(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import json
    import zipfile

    ws = _setup_workspace(tmp_path, monkeypatch)
    clean_doc = _make_clean_harvard_docx(ws / "clean-source.docx")
    crafted = ws / "malicious-rels.docx"
    attacker_sentinel = "ATTACKER_SECRET_TARGET_987654"
    poisoned_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" '
        f'Target="../{attacker_sentinel}.xml"/>'
        "</Relationships>"
    ).encode()

    with zipfile.ZipFile(clean_doc, "r") as zin, zipfile.ZipFile(crafted, "w") as zout:
        for info in zin.infolist():
            if info.filename != "word/_rels/document.xml.rels":
                zout.writestr(info, zin.read(info.filename))
        zout.writestr("word/_rels/document.xml.rels", poisoned_rels)

    res = dispatch_writer_tool(
        "camp_cite",
        {
            "action": "convert",
            "target_style": "apa7",
            "file_path": str(crafted),
        },
    )
    sc = _assert_conforms(res)
    assert sc["ok"] is False
    assert sc["error_code"] == "corrupt-docx"
    assert sc["data"]["verdict"] == "refused"
    assert sc["data"]["untrusted"] is True
    assert sc["data"]["untrusted_notice"] == UNTRUSTED_FENCE
    dumped = json.dumps(res.model_dump(by_alias=True, exclude_none=False))
    assert attacker_sentinel not in dumped
