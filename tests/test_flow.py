import zipfile

from helpers import (
    ESSAY,
    OTHER,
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
from essay_writer.workspace.copy import essay_shelf_get, essay_shelf_put
from essay_writer.workspace.files import essay_originals


def test_research_validate_word_and_local_shelf(workspace):
    write_upload(workspace)
    write_upload(workspace, name="unread.md", text="Not gathered.\n")
    brief = workspace / "Essay-writer" / ESSAY / "brief.md"
    brief.parent.mkdir(parents=True, exist_ok=True)
    brief.write_text("Genre: report\n", encoding="utf-8")
    seq = open_sequence()
    listed = essay_originals(ESSAY, "list")
    assert {item["name"] for item in listed["uploads"]} == {"smith.md", "unread.md"}

    draft = essay_research_summary(seq, TOPIC, "preview", [marker_source()])
    assert draft["ok"] is True
    assert draft["stored"] is False
    assert any(item.endswith("unread.md") for item in draft["not_opened"])
    assert draft["resolvers_called"] == []
    assert all("doi" in gap or "pages" in gap or "accessed" in gap for gap in draft["gaps"])

    confirmed = essay_research_summary(
        seq,
        TOPIC,
        "save",
        [marker_source()],
        previewFingerprint=card_digest_for(seq, "essay_research_summary"),
    )
    assert confirmed["stored"] is True

    checked = essay_pack_validate(seq, marker_pack(), "preview")
    assert checked["passed"] is True
    assert checked["stored"] is False
    recorded = essay_pack_validate(seq, marker_pack(), "save")
    assert recorded["recorded_pass"] is True

    mark_stage7_edited(seq)
    preview = essay_pack_render_word(seq, marker_pack(), "preview", stage="7")
    assert preview["wrote"] is False
    assert "Conclusion: noted" not in preview["cover"]
    assert "Conclusion: open — not a settled finding" not in preview["cover"]
    assert marker_pack()["conclusion"] == "noted"
    target = workspace / "Essay-writer" / ESSAY / "versions" / "1" / "output" / f"{seq}.docx"
    assert not target.exists()
    assert not (workspace / "Essay-writer" / ESSAY / "output" / f"{ESSAY}.docx").exists()

    written = essay_pack_render_word(seq, marker_pack(), "save", stage="7")
    assert written["wrote"] is True
    assert target.is_file()
    xml = zipfile.ZipFile(target).read("word/document.xml").decode("utf-8")
    assert "References" in xml
    assert "Smith, J." in xml
    assert "Conclusion: noted" not in xml
    assert "The conclusion is noted." not in written["next"]
    assert "The conclusion is open, not a settled finding." not in written["next"]
    assert "conclusion_line" not in written
    assert "Student" not in xml
    assert "doi:" not in xml

    shelf_draft = essay_shelf_put(seq, marker_pack(), "preview")
    assert shelf_draft["wrote"] is False
    assert (
        shelf_draft["path"] == f"Essay-writer/{ESSAY}/versions/1/copy/{shelf_draft['copy_id']}.json"
    )
    assert not (workspace / "Essay-writer" / ESSAY / "copy").exists()
    shelf_done = essay_shelf_put(seq, marker_pack(), "save")
    assert shelf_done["stored"] is True
    assert shelf_done["path"] == shelf_draft["path"]
    other = essay_shelf_get(OTHER, shelf_done["copy_id"], "preview")
    assert other["ok"] is False
    label = essay_shelf_get(seq, shelf_done["copy_id"], "preview")
    assert "draft" not in label
    full = essay_shelf_get(seq, shelf_done["copy_id"], "save")
    assert full["draft"]["title"] == pack()["title"]


def test_research_pack_on_confirm_with_fixture_lookup(workspace, monkeypatch):
    from essay_writer.research.resolvers import FIXTURE_TITLE

    monkeypatch.setenv("ESSAY_WRITER_RESOLVERS", "fixture")
    text = f"Smith, J. (2020) {FIXTURE_TITLE}.\nThe Strait handles a large share of flows.\n"
    write_upload(workspace, text=text)
    seq = open_sequence()
    payload = source()
    payload["title"] = FIXTURE_TITLE
    essay_research_summary(seq, TOPIC, "preview", [payload])
    confirmed = essay_research_summary(
        seq,
        TOPIC,
        "save",
        [payload],
        previewFingerprint=card_digest_for(seq, "essay_research_summary"),
    )
    assert confirmed["stored"] is True
    assert confirmed["sources"][0]["doi"] == "10.5555/fixture-chokepoint"
    assert confirmed["research_pack"]["resolvers_called"]


def test_pdf_is_refused(workspace):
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
    result = essay_pack_render_word(seq, pack(format="pdf"), "preview")
    assert result["refused"] == "word-only"
    assert result["wrote"] is False
