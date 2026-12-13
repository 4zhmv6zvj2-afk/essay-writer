"""Regression tests for saved-draft reuse on validate/render-word and cover-page footer suppression."""

from __future__ import annotations

import asyncio
import copy
import io
import json
import zipfile
from pathlib import Path
from typing import Any

from docx import Document
from helpers import (
    ESSAY,
    TEXT,
    TOPIC,
    card_digest_for,
    marker_pack,
    open_sequence,
    plant_stage6_pass_record,
    source,
    store_confirmed_question,
    write_upload,
)

from essay_writer.research.research import essay_research_summary
from essay_writer.server import build_server
from essay_writer.word.essay_draft import write_critical_review_docx
from essay_writer.word.validate import essay_pack_validate, pack_identity
from essay_writer.word.word import (
    empty_footer_refusal,
    essay_pack_render_word,
    render_word,
    word_manifest,
    write_docx,
)
from essay_writer.workspace.paths import work_dir
from essay_writer.workspace.state import load_state


def _confirm_summary_research(workspace: Path, *, text: str | None = None) -> tuple[str, Path]:
    upload = write_upload(workspace, text=text) if text is not None else write_upload(workspace)
    seq = open_sequence()
    store_confirmed_question(seq, TOPIC)
    preview = essay_research_summary(seq, TOPIC, "preview", [source()])
    assert preview["ok"] is True, preview
    saved = essay_research_summary(
        seq,
        TOPIC,
        "save",
        [source()],
        previewFingerprint=card_digest_for(seq, "essay_research_summary"),
    )
    assert saved["ok"] is True, saved
    return seq, upload


def _draft_for(seq: str, **overrides: Any) -> dict[str, Any]:
    body = marker_pack(essay_id=ESSAY, **overrides)
    body["essay_id"] = seq
    return body


def test_validate_save_reuses_pending_preview_and_refuses_missing_or_mismatched(
    workspace: Path,
) -> None:
    seq, upload = _confirm_summary_research(workspace)
    draft = _draft_for(seq)

    # Refuses cleanly when no preview exists on disk.
    no_preview = essay_pack_validate(seq, step="save")
    assert no_preview["ok"] is False, no_preview
    assert no_preview["refused"] == "preview"
    assert no_preview["stored"] is False

    # Preview returns both digest and previewFingerprint.
    preview = essay_pack_validate(seq, draft, "preview")
    assert preview["ok"] is True, preview
    assert preview["passed"] is True, preview
    assert isinstance(preview.get("digest"), str) and len(preview["digest"]) == 64
    assert preview.get("previewFingerprint") == preview["digest"]

    # Wrong previewFingerprint is strictly refused.
    wrong_fp = essay_pack_validate(seq, step="save", previewFingerprint="0" * 64)
    assert wrong_fp["ok"] is False, wrong_fp
    assert wrong_fp["refused"] == "preview"
    assert wrong_fp["stored"] is False

    # Changing a gathered source file invalidates the pending preview fingerprint.
    original_text = upload.read_text(encoding="utf-8")
    upload.write_text(original_text + "\nExtra changed line.\n", encoding="utf-8")
    stale = essay_pack_validate(seq, step="save")
    assert stale["ok"] is False, stale
    assert stale["refused"] == "preview"
    assert stale["stored"] is False
    upload.write_text(original_text, encoding="utf-8")

    # Save with draft omitted reuses the exact pending preview and writes identical validation state.
    saved = essay_pack_validate(seq, step="save")
    assert saved["ok"] is True, saved
    assert saved["stored"] is True
    assert saved["recorded_pass"] is True
    identity = pack_identity(seq, draft)
    assert saved["pack_digest"] == identity
    state = load_state(seq)
    assert identity in state["validations"]
    assert state["validations"][identity]["ok"] is True

    # Re-saving after the pending preview has been consumed is refused.
    replay = essay_pack_validate(seq, step="save")
    assert replay["ok"] is False, replay
    assert replay["refused"] == "preview"
    assert replay["stored"] is False

    # Explicit previewFingerprint + use_saved_draft=True also succeeds on a fresh preview.
    preview2 = essay_pack_validate(seq, draft, "preview")
    assert preview2["ok"] is True, preview2
    saved2 = essay_pack_validate(
        seq,
        draft=None,
        step="save",
        previewFingerprint=preview2["previewFingerprint"],
        use_saved_draft=True,
    )
    assert saved2["ok"] is True, saved2
    assert saved2["stored"] is True
    assert saved2["pack_digest"] == identity

    # Explicit draft={...} backward compatibility remains intact.
    preview3 = essay_pack_validate(seq, draft, "preview")
    assert preview3["ok"] is True, preview3
    saved3 = essay_pack_validate(seq, draft, "save")
    assert saved3["ok"] is True, saved3
    assert saved3["stored"] is True


def test_render_word_preview_and_save_reuse_validated_draft_and_preserve_gates(
    workspace: Path,
) -> None:
    seq, upload = _confirm_summary_research(workspace)
    draft = _draft_for(seq)
    look_text = "\n\n".join(section["body"] for section in draft["sections"])
    plant_stage6_pass_record(seq, look=look_text)

    # Preview without draft refuses cleanly when no validated draft exists yet.
    no_val = essay_pack_render_word(seq, step="preview", stage="6")
    assert no_val["ok"] is False, no_val
    assert no_val["refused"] == "validate"
    assert no_val["wrote"] is False

    # Validate (preview with draft -> save without draft).
    val_prev = essay_pack_validate(seq, draft, "preview")
    assert val_prev["ok"] is True, val_prev
    val_save = essay_pack_validate(seq, step="save")
    assert val_save["ok"] is True and val_save["stored"] is True, val_save

    # Render-word save without a prior render-word preview is refused (Confirm gate stays intact).
    no_render_prev = essay_pack_render_word(seq, step="save", stage="6")
    assert no_render_prev["ok"] is False, no_render_prev
    assert no_render_prev["refused"] == "preview"
    assert no_render_prev["wrote"] is False

    # Render-word preview with draft omitted loads the saved validated draft and runs full checks.
    render_prev = essay_pack_render_word(seq, step="preview", stage="6")
    assert render_prev["ok"] is True, render_prev
    assert render_prev["wrote"] is False
    assert render_prev["validation_confirmed"] is True
    assert render_prev["pack_digest"] == val_save["pack_digest"]
    assert isinstance(render_prev.get("digest"), str) and len(render_prev["digest"]) == 64
    assert render_prev.get("previewFingerprint") == render_prev["digest"]

    # Wrong previewFingerprint is strictly refused on save.
    bad_fp = essay_pack_render_word(seq, step="save", stage="6", previewFingerprint="f" * 64)
    assert bad_fp["ok"] is False, bad_fp
    assert bad_fp["refused"] == "preview"
    assert bad_fp["wrote"] is False

    # Changing a gathered source file after render-word preview refuses save.
    original_text = upload.read_text(encoding="utf-8")
    upload.write_text(original_text + "\nSource file changed.\n", encoding="utf-8")
    stale_save = essay_pack_render_word(seq, step="save", stage="6")
    assert stale_save["ok"] is False, stale_save
    assert stale_save["refused"] == "preview"
    assert stale_save["wrote"] is False
    upload.write_text(original_text, encoding="utf-8")

    # Render-word save with draft omitted writes the exact .docx and passes all gates.
    render_save = essay_pack_render_word(
        seq,
        step="save",
        stage="6",
        previewFingerprint=render_prev["previewFingerprint"],
    )
    assert render_save["ok"] is True, render_save
    assert render_save["wrote"] is True
    assert render_save["stored"] is True
    out_docx = work_dir(seq) / "output" / f"{seq}.docx"
    assert out_docx.is_file()
    assert (work_dir(seq) / "draft.json").is_file()
    assert empty_footer_refusal(out_docx) is None

    # Re-saving after consumption is refused.
    replay = essay_pack_render_word(seq, step="save", stage="6")
    assert replay["ok"] is False, replay
    assert replay["refused"] == "preview"
    assert replay["wrote"] is False


def test_render_word_preview_falls_back_to_matching_draft_json_only(
    workspace: Path,
) -> None:
    seq, _upload = _confirm_summary_research(workspace)
    draft = _draft_for(seq)
    look_text = "\n\n".join(section["body"] for section in draft["sections"])
    plant_stage6_pass_record(seq, look=look_text)

    assert essay_pack_validate(seq, draft, "preview")["ok"] is True
    val_save = essay_pack_validate(seq, step="save")
    assert val_save["stored"] is True

    # Remove the cached validate draft record so render-word must verify draft.json against state.
    validate_draft_dir = work_dir(seq) / ".drafts" / "essay_draft_validate"
    for item in validate_draft_dir.glob("*.json"):
        item.unlink()

    # Unvalidated / mismatched draft.json must be refused.
    tampered = copy.deepcopy(draft)
    tampered["title"] = "Tampered title not validated"
    (work_dir(seq) / "draft.json").write_text(
        json.dumps(tampered, indent=2) + "\n", encoding="utf-8"
    )
    refused = essay_pack_render_word(seq, step="preview", stage="6", use_saved_draft=True)
    assert refused["ok"] is False, refused
    assert refused["refused"] == "validate"
    assert refused["wrote"] is False

    # Matching draft.json succeeds on preview.
    (work_dir(seq) / "draft.json").write_text(json.dumps(draft, indent=2) + "\n", encoding="utf-8")
    ok_preview = essay_pack_render_word(seq, step="preview", stage="6", use_saved_draft=True)
    assert ok_preview["ok"] is True, ok_preview
    assert ok_preview["validation_confirmed"] is True


def test_omitting_critical_reviews_loads_stored_stage_4b_reviews(workspace: Path) -> None:
    text = TEXT + "Alternative shipping corridors raise transit insurance premiums sharply.\n"
    seq, _upload = _confirm_summary_research(workspace, text=text)

    reviews_dir = work_dir(seq) / "output" / "reviews"
    reviews_dir.mkdir(parents=True, exist_ok=True)
    (reviews_dir / "src-1.md").write_text(
        "Smith (2020) examines maritime bottlenecks. "
        "Key quote: The Strait handles a large share of flows.\n",
        encoding="utf-8",
    )

    # Draft omits critical_reviews; quote matches stored Stage 4b review -> passes.
    good_draft = _draft_for(seq)
    assert "critical_reviews" not in good_draft
    val_prev = essay_pack_validate(seq, good_draft, "preview")
    assert val_prev["ok"] is True, val_prev
    assert val_prev["passed"] is True, val_prev
    val_save = essay_pack_validate(seq, step="save")
    assert val_save["ok"] is True and val_save["stored"] is True, val_save

    look_text = "\n\n".join(section["body"] for section in good_draft["sections"])
    plant_stage6_pass_record(seq, look=look_text)
    word_prev = essay_pack_render_word(seq, step="preview", stage="6")
    assert word_prev["ok"] is True, word_prev

    # Draft omits critical_reviews; quote is in source file but NOT in stored Stage 4b review -> blocked.
    bad_source = copy.deepcopy(good_draft["sources"][0])
    bad_source["quote"] = "Alternative shipping corridors raise transit insurance premiums sharply."
    bad_draft = _draft_for(seq, sources=[bad_source])
    assert "critical_reviews" not in bad_draft
    blocked = essay_pack_validate(seq, bad_draft, "preview")
    assert blocked["ok"] is False, blocked
    assert blocked["refused"] == "critical-review"


def test_cover_page_hides_page_number_on_page_1_and_keeps_valid_main_footer(
    workspace: Path, tmp_path: Path
) -> None:
    seq, _upload = _confirm_summary_research(workspace)
    draft = _draft_for(seq)
    sources = [
        {
            "short_id": "S1",
            "source_id": "doi:10.1000/strait",
            "author": "Smith, J.",
            "year": "2020",
            "title": "Chokepoints and crude",
            "container": "Maritime Policy",
            "volume": "12",
            "issue": "3",
            "pages": "4-9",
            "doi": "10.1000/strait",
        }
    ]
    record = {
        "title": "Chokepoints on the corridor",
        "sections": [
            {"heading": "Introduction", "paragraphs": ["The corridor depends on a strait [@S1]."]}
        ],
    }

    # 1. render_word with cover page (both centered and right-aligned layout).
    for align in ("center", "right"):
        raw = render_word(
            record,
            sources,
            {"module": ESSAY, "question": record["title"], "page_layout": {"page_number": align}},
        )
        out = tmp_path / f"render-{align}.docx"
        out.write_bytes(raw)
        assert empty_footer_refusal(out) is None

        doc = Document(io.BytesIO(raw))
        section = doc.sections[0]
        assert section.different_first_page_header_footer is True
        assert "PAGE" in section.footer._element.xml
        assert "instrText" in section.footer._element.xml
        assert "PAGE" not in section.first_page_footer._element.xml
        assert "instrText" not in section.first_page_footer._element.xml
        with zipfile.ZipFile(out, "r") as zf:
            doc_xml = zf.read("word/document.xml").decode("utf-8")
            footer_xml = zf.read("word/footer1.xml").decode("utf-8")
        assert "<w:titlePg" in doc_xml
        assert "PAGE" in footer_xml and "instrText" in footer_xml
        expected_align = 'w:val="right"' if align == "right" else 'w:val="center"'
        assert expected_align in footer_xml

    # 2. write_docx with cover page.
    prepared, report = word_manifest(seq, draft, product_log=False)
    write_out = work_dir(seq) / "output" / "cover-footer-check.docx"
    write_docx(seq, prepared, report, write_out, product_log=False)
    assert empty_footer_refusal(write_out) is None
    written_doc = Document(str(write_out))
    assert written_doc.sections[0].different_first_page_header_footer is True
    assert "PAGE" in written_doc.sections[0].footer._element.xml
    assert "PAGE" not in written_doc.sections[0].first_page_footer._element.xml

    # 3. Non-cover document does not suppress page 1 footer.
    review_out = work_dir(seq) / "output" / "reviews" / "non-cover.docx"
    write_critical_review_docx(review_out, "Critical note body.")
    assert empty_footer_refusal(review_out) is None
    review_doc = Document(str(review_out))
    assert review_doc.sections[0].different_first_page_header_footer is False

    # 4. empty_footer_refusal accepts Word-resaved footer2.xml as default footer when footer1.xml is first-page empty.
    resaved = tmp_path / "resaved-footer2.docx"
    with (
        zipfile.ZipFile(tmp_path / "render-center.docx", "r") as zin,
        zipfile.ZipFile(resaved, "w", compression=zipfile.ZIP_DEFLATED) as zout,
    ):
        empty_ftr = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<w:ftr xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            "<w:p/></w:ftr>"
        )
        for info in zin.infolist():
            data = zin.read(info.filename)
            if info.filename == "word/footer1.xml":
                zout.writestr("word/footer1.xml", empty_ftr.encode("utf-8"))
                zout.writestr("word/footer2.xml", data)
            elif info.filename == "word/_rels/document.xml.rels":
                rels = data.decode("utf-8").replace(
                    'Target="footer1.xml"/>',
                    'Target="footer2.xml"/>'
                    '<Relationship Id="rId99" '
                    'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/footer" '
                    'Target="footer1.xml"/>',
                )
                zout.writestr(info, rels.encode("utf-8"))
            elif info.filename == "word/document.xml":
                doc_xml = data.decode("utf-8").replace(
                    '<w:footerReference w:type="default"',
                    '<w:footerReference w:type="first" r:id="rId99"/>'
                    '<w:footerReference w:type="default"',
                )
                zout.writestr(info, doc_xml.encode("utf-8"))
            else:
                zout.writestr(info, data)
    assert empty_footer_refusal(resaved) is None

    # 5. empty_footer_refusal strictly refuses when PAGE is ONLY on first-page footer and default footer is empty.
    first_only = tmp_path / "first-only.docx"
    with (
        zipfile.ZipFile(resaved, "r") as zin,
        zipfile.ZipFile(first_only, "w", compression=zipfile.ZIP_DEFLATED) as zout,
    ):
        f1 = zin.read("word/footer1.xml")
        f2 = zin.read("word/footer2.xml")
        for info in zin.infolist():
            if info.filename == "word/footer1.xml":
                zout.writestr(info, f2)
            elif info.filename == "word/footer2.xml":
                zout.writestr(info, f1)
            else:
                zout.writestr(info, zin.read(info.filename))
    refused_first_only = empty_footer_refusal(first_only)
    assert refused_first_only is not None and refused_first_only["refused"] == "footer"


def test_mcp_tool_schemas_allow_omitting_draft_and_passing_fingerprint(
    workspace: Path,
) -> None:
    server = build_server()

    async def _list():
        return await server.list_tools()

    async def _call(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        result = await server.call_tool(name, arguments)
        for block in getattr(result, "content", ()):
            text = getattr(block, "text", None)
            if isinstance(text, str):
                return json.loads(text)
        raise AssertionError(f"no text block returned for {name}: {result!r}")

    tools = {tool.name: tool for tool in asyncio.run(_list())}
    for name in ("essay_draft_validate", "essay_draft_render_word"):
        schema = tools[name].input_schema
        props = schema.get("properties") or {}
        required = set(schema.get("required") or ())
        assert "draft" in props
        assert "draft" not in required
        assert "previewFingerprint" in props
        assert "previewFingerprint" not in required
        assert "use_saved_draft" in props
        assert "use_saved_draft" not in required

    # End-to-end MCP call_tool flow omitting draft on validate(save) and render_word(preview/save),
    # including a minimal draft without redundant assessment field.
    seq, _upload = _confirm_summary_research(workspace)
    draft = _draft_for(seq, genre="report")
    draft.pop("assessment", None)
    look_text = "\n\n".join(section["body"] for section in draft["sections"])
    plant_stage6_pass_record(seq, look=look_text)

    val_prev = asyncio.run(
        _call("essay_draft_validate", {"essay_id": seq, "draft": draft, "step": "preview"})
    )
    assert val_prev["ok"] is True, val_prev
    val_save = asyncio.run(
        _call(
            "essay_draft_validate",
            {
                "essay_id": seq,
                "step": "save",
                "previewFingerprint": val_prev["previewFingerprint"],
            },
        )
    )
    assert val_save["ok"] is True and val_save["stored"] is True, val_save

    word_prev = asyncio.run(
        _call("essay_draft_render_word", {"essay_id": seq, "step": "preview", "stage": "6"})
    )
    assert word_prev["ok"] is True and word_prev["validation_confirmed"] is True, word_prev

    word_save = asyncio.run(
        _call(
            "essay_draft_render_word",
            {
                "essay_id": seq,
                "step": "save",
                "stage": "6",
                "previewFingerprint": word_prev["previewFingerprint"],
            },
        )
    )
    assert word_save["ok"] is True and word_save["wrote"] is True, word_save
    assert empty_footer_refusal(work_dir(seq) / "output" / f"{seq}.docx") is None


def test_empty_footer_refusal_deduplicates_duplicate_refs_and_rejects_symlinks(
    tmp_path: Path,
) -> None:
    """Crafted .docx with 1,000+ duplicate w:footerReference elements finishes in <50ms; symlinks refused."""
    import time

    # 1. Symlink to a valid docx with a PAGE footer must still be refused.
    valid = tmp_path / "valid.docx"
    valid_bytes = render_word(
        {"title": "Valid", "sections": [{"heading": "Intro", "paragraphs": ["Body text."]}]},
        [],
        {"module": "MOD1004AA"},
    )
    valid.write_bytes(valid_bytes)
    assert empty_footer_refusal(valid) is None
    link = tmp_path / "link.docx"
    link.symlink_to(valid)
    sym_refusal = empty_footer_refusal(link)
    assert sym_refusal is not None and sym_refusal["refused"] == "footer"

    # 2. Crafted .docx with 1,200 duplicate default w:footerReference elements pointing to a ~1.5 MB footer
    # without PAGE must deduplicate and refuse in <50ms instead of decompressing ~1.8 GB.
    crafted = tmp_path / "crafted-dup-footers.docx"
    w_ns = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    r_ns = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    refs_xml = "".join('<w:footerReference w:type="default" r:id="rId1"/>' for _ in range(1200))
    doc_xml = (
        f'<?xml version="1.0" encoding="UTF-8"?>'
        f'<w:document xmlns:w="{w_ns}" xmlns:r="{r_ns}">'
        f"<w:body><w:sectPr>{refs_xml}</w:sectPr></w:body></w:document>"
    ).encode()
    rels_xml = (
        b'<?xml version="1.0" encoding="UTF-8"?>'
        b'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        b'<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/footer" Target="footer1.xml"/>'
        b"</Relationships>"
    )
    # ~1.5 MB uncompressed XML (compresses to ~2 KB with ZIP_DEFLATED), under MAX_FOOTER_XML_BYTES.
    padding = "<!-- " + ("A" * 1_400_000) + " -->"
    footer_xml = (
        f'<?xml version="1.0" encoding="UTF-8"?><w:ftr xmlns:w="{w_ns}">{padding}</w:ftr>'
    ).encode()
    with zipfile.ZipFile(crafted, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("word/document.xml", doc_xml)
        zf.writestr("word/_rels/document.xml.rels", rels_xml)
        zf.writestr("word/footer1.xml", footer_xml)

    started = time.perf_counter()
    refused = empty_footer_refusal(crafted)
    elapsed = time.perf_counter() - started
    assert refused is not None and refused["refused"] == "footer"
    assert elapsed < 0.05, f"empty_footer_refusal took {elapsed * 1000:.1f}ms (amplification!)"

    # 3. Crafted .docx with >16 distinct default footer members caps checks at 16.
    many = tmp_path / "many-footers.docx"
    refs_25 = "".join(f'<w:footerReference w:type="default" r:id="rId{i}"/>' for i in range(1, 26))
    rels_25 = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        + "".join(
            f'<Relationship Id="rId{i}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/footer" Target="footer{i}.xml"/>'
            for i in range(1, 26)
        )
        + "</Relationships>"
    ).encode("utf-8")
    doc_25 = (
        f'<?xml version="1.0" encoding="UTF-8"?>'
        f'<w:document xmlns:w="{w_ns}" xmlns:r="{r_ns}">'
        f"<w:body><w:sectPr>{refs_25}</w:sectPr></w:body></w:document>"
    ).encode()
    with zipfile.ZipFile(many, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("word/document.xml", doc_25)
        zf.writestr("word/_rels/document.xml.rels", rels_25)
        for i in range(1, 26):
            body = (
                f'<w:ftr xmlns:w="{w_ns}"><w:p><w:r><w:instrText>PAGE</w:instrText></w:r></w:p></w:ftr>'
                if i == 25
                else f'<w:ftr xmlns:w="{w_ns}"><w:p/></w:ftr>'
            )
            zf.writestr(f"word/footer{i}.xml", body.encode("utf-8"))
    # Footer #25 is beyond the 16-member cap, so it is not scanned and the file is refused.
    capped = empty_footer_refusal(many)
    assert capped is not None and capped["refused"] == "footer"
