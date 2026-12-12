import re
import zipfile

from helpers import (
    ESSAY,
    OTHER,
    REPORT_HEADINGS,
    TOPIC,
    card_digest_for,
    mark_stage7_edited,
    marker_pack,
    marker_source,
    open_sequence,
    pack,
    source,
    write_upload,
)

from essay_writer.research.research import essay_research_summary
from essay_writer.word.validate import essay_pack_validate
from essay_writer.word.word import essay_pack_render_word


def _confirm_pipeline(workspace, essay_id=ESSAY, body=None, *, src=None):
    write_upload(workspace, essay_id=essay_id)
    brief = workspace / "Essay-writer" / essay_id / "brief.md"
    brief.parent.mkdir(parents=True, exist_ok=True)
    if not brief.is_file():
        genre = "report" if essay_id == ESSAY else "essay"
        brief.write_text(f"Genre: {genre}\n", encoding="utf-8")
    seq = open_sequence(essay_id)
    chosen = src or marker_source(essay_id)
    essay_research_summary(seq, TOPIC, "preview", [chosen])
    essay_research_summary(
        seq,
        TOPIC,
        "save",
        [chosen],
        previewFingerprint=card_digest_for(seq, "essay_research_summary"),
    )
    payload = body or marker_pack(essay_id)
    essay_pack_validate(seq, payload, "preview")
    essay_pack_validate(seq, payload, "save")
    mark_stage7_edited(seq)
    preview = essay_pack_render_word(seq, payload, "preview", stage="7")
    written = essay_pack_render_word(seq, payload, "save", stage="7")
    number = seq.rsplit("-", 1)[-1]
    path = workspace / "Essay-writer" / essay_id / "versions" / number / "output" / f"{seq}.docx"
    xml = zipfile.ZipFile(path).read("word/document.xml").decode("utf-8")
    return preview, written, xml, path


def _plain_text(xml: str) -> str:
    return re.sub(r"<[^>]+>", "", xml)


def test_docx_layout_preview_matches_file(workspace):
    preview, written, xml, _path = _confirm_pipeline(workspace)
    assert written["wrote"] is True
    assert preview["wrote"] is False
    assert preview["headings"] == list(REPORT_HEADINGS)
    assert preview["genre"] == "report"
    for heading in preview["headings"]:
        assert heading in xml
    assert preview["cover"] == written["cover"]
    assert "Chokepoints on the corridor" in xml
    assert "Word count:" in xml
    for ref in preview["references"]:
        assert ref in _plain_text(xml)
    assert "References" in xml
    assert "Conclusion: noted" not in xml
    assert "Conclusion: open — not a settled finding" not in xml
    assert written["wrote"] is True
    _noted_prev, noted_written, _noted_xml, _ = _confirm_pipeline(workspace)
    assert "The conclusion is noted." not in noted_written["next"]
    assert "conclusion_line" not in noted_written
    assert "Student" not in xml
    assert "doi:" not in xml
    assert 'w:ascii="Arial"' in xml or "Arial" in xml
    assert 'w:val="Heading1"' in xml
    assert 'w:line="360"' in xml or 'w:lineRule="auto"' in xml
    assert 'w:firstLine="-720"' in xml or 'w:firstLine="-7200"' in xml or 'w:left="720"' in xml
    footer = zipfile.ZipFile(_path).read("word/footer1.xml").decode("utf-8")
    assert "PAGE" in footer


def test_open_conclusion_cover_line(workspace):
    open_pack = marker_pack(conclusion="open")
    preview, written, xml, _ = _confirm_pipeline(workspace, body=open_pack)
    assert open_pack["conclusion"] == "open"
    assert "Conclusion: open — not a settled finding" not in preview["cover"]
    assert "Conclusion: noted" not in preview["cover"]
    assert "Conclusion: open — not a settled finding" not in xml
    assert "Conclusion: noted" not in xml
    assert written["wrote"] is True
    assert "The conclusion is open, not a settled finding." not in written["next"]
    assert "The conclusion is noted." not in written["next"]
    assert "conclusion_line" not in written


def test_report_refuses_essay_only_headings(workspace):
    write_upload(workspace)
    seq = open_sequence()
    essay_research_summary(seq, TOPIC, "preview", [source()])
    essay_research_summary(
        seq,
        TOPIC,
        "save",
        [source()],
        previewFingerprint=card_digest_for(seq, "essay_research_summary"),
    )
    essay_only = pack(
        sections=[
            {
                "heading": "Introduction",
                "body": "The corridor depends on a narrow strait (Smith, 2020).",
            },
            {
                "heading": "Conclusion",
                "body": "The Strait handles a large share of flows (Smith, 2020).",
            },
        ],
    )
    result = essay_pack_validate(seq, essay_only, "preview")
    assert result["passed"] is False
    assert any(item["code"] == "genre" for item in result["blockers"])
    preview = essay_pack_render_word(seq, essay_only, "preview", stage="6")
    assert preview["wrote"] is False


def test_section_plan_from_brief_is_enforced(workspace):
    write_upload(workspace)
    seq = open_sequence()
    essay_research_summary(seq, TOPIC, "preview", [source()])
    essay_research_summary(
        seq,
        TOPIC,
        "save",
        [source()],
        previewFingerprint=card_digest_for(seq, "essay_research_summary"),
    )
    plan = ["Introduction", "Custom brief section", "Conclusion"]
    payload = pack(
        section_plan=plan,
        sections=[
            {"heading": "Introduction", "body": "Scope (Smith, 2020)."},
            {"heading": "Wrong heading", "body": "Detail (Smith, 2020)."},
            {
                "heading": "Conclusion",
                "body": "The Strait handles a large share of flows (Smith, 2020).",
            },
        ],
    )
    result = essay_pack_validate(seq, payload, "preview")
    assert result["passed"] is False
    assert any(item["code"] == "genre" for item in result["blockers"])


def test_word_count_uses_brief_citation_rule(workspace):
    write_upload(workspace, essay_id="MOD1011AA")
    write_upload(workspace, essay_id="MOD1008AA")
    essay_sections = {
        "sections": [
            {
                "heading": "Introduction",
                "body": "Flows matter [@S1] and trade shifts [@S1].",
            },
            {
                "heading": "Conclusion",
                "body": "The Strait handles a large share of flows [@S1].",
            },
        ],
    }
    report_sections = {
        "sections": [
            {"heading": "Introduction", "body": "Flows matter [@S1]."},
            {"heading": "Market analysis", "body": "Trade shifts matter [@S1]."},
            {
                "heading": "Conclusion",
                "body": "The Strait handles a large share of flows [@S1].",
            },
        ],
    }
    for essay_id, expected, sections in (
        ("MOD1011AA", 13, essay_sections),
        ("MOD1008AA", 19, report_sections),
    ):
        seq = open_sequence(essay_id)
        essay_research_summary(seq, TOPIC, "preview", [source(essay_id)])
        essay_research_summary(
            seq,
            TOPIC,
            "save",
            [source(essay_id)],
            previewFingerprint=card_digest_for(seq, "essay_research_summary"),
        )
        src = dict(source(essay_id), short_id="S1")
        payload = pack(essay_id, conclusion="open", sources=[src], **sections)
        report = essay_pack_validate(seq, payload, "preview")
        assert report["word_count"]["counted"] == expected


def test_cross_essay_pack_refused_on_word(workspace):
    write_upload(workspace)
    seq = open_sequence()
    essay_research_summary(seq, TOPIC, "preview", [source()])
    essay_research_summary(
        seq,
        TOPIC,
        "save",
        [source()],
        previewFingerprint=card_digest_for(seq, "essay_research_summary"),
    )
    foreign = pack(OTHER)
    result = essay_pack_render_word(seq, foreign, "preview", stage="6")
    assert result["ok"] is False
    assert any(item["code"] == "cross-essay" for item in result["blockers"])


def test_pdf_request_writes_nothing(workspace):
    write_upload(workspace)
    seq = open_sequence()
    essay_research_summary(seq, TOPIC, "preview", [source()])
    essay_research_summary(
        seq,
        TOPIC,
        "save",
        [source()],
        previewFingerprint=card_digest_for(seq, "essay_research_summary"),
    )
    result = essay_pack_render_word(seq, pack(format="pdf"), "preview", stage="6")
    assert result["refused"] == "word-only"
    assert result["wrote"] is False
    target = workspace / "Essay-writer" / ESSAY / "output" / f"{ESSAY}.docx"
    assert not target.exists()
    output = workspace / "Essay-writer" / ESSAY / "versions" / "1" / "output"
    assert not (output / f"{seq}.docx").exists()
    assert not list(output.glob("*.pdf"))
