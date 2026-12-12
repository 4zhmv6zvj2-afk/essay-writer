"""House labels stay out of stage prompts and Word bytes."""

import re
import zipfile
from pathlib import Path

from helpers import (
    ESSAY,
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

from essay_writer.citations.annotation_prose import ANNOTATION_PARTS
from essay_writer.citations.not_in_sources import check_claims
from essay_writer.research.research import essay_research_summary
from essay_writer.stages.stage_llm import all_stage_settings, stage_settings
from essay_writer.stages.writing_basics import CHECKLISTS
from essay_writer.student_voice import (
    for_word,
    say,
    strip_word_labels,
)
from essay_writer.word.essay_draft import write_annotation_docx
from essay_writer.word.review import REVIEW_PROMPT
from essay_writer.word.validate import essay_pack_validate
from essay_writer.word.word import essay_pack_render_word

REPO = Path(__file__).resolve().parents[1]
JOURNAL = (
    "Smith, J. (2020) Chokepoints and crude. Maritime Policy 12(3) pp. 4-9. doi:10.1000/strait\n"
    "The Strait handles a large share of flows.\n"
    "The authors confirm the limit in the gathered file.\n"
)
NOTE = (
    "Smith (2020) argues the corridor is narrow. The authors confirm the limit. "
    'The paper says "The Strait handles a large share of flows."'
)


def _zip_text(path: Path) -> str:
    chunks: list[str] = []
    with zipfile.ZipFile(path) as archive:
        for name in archive.namelist():
            if name.endswith(".xml"):
                chunks.append(archive.read(name).decode("utf-8"))
    return "\n".join(chunks)


def _plain(xml: str) -> str:
    return re.sub(r"<[^>]+>", "", xml)


def test_stage_prompts_and_pasted_notes_omit_house_labels():
    for stage, item in all_stage_settings().items():
        assert isinstance(item["prompt_overlay"], str) and item["prompt_overlay"].strip(), stage
        assert "confirmPhase" not in item["prompt_overlay"], stage
        assert "cardDigest" not in item["prompt_overlay"], stage
    for stage, lines in CHECKLISTS.items():
        joined = "\n".join(lines)
        assert isinstance(joined, str) and joined.strip(), stage
        assert "invent-forbid" not in joined.casefold(), stage
    assert "invent-forbid" not in REVIEW_PROMPT.casefold()
    assert stage_settings("eqr")["prompt_overlay"] == REVIEW_PROMPT
    folded = "\n".join(item["prompt_overlay"] for item in all_stage_settings().values()).casefold()
    assert "do not invent sources" in folded
    assert "do not invent sources" in stage_settings("annotated-bibliography")["prompt_overlay"]
    assert "do not invent sources" in stage_settings("5")["prompt_overlay"].casefold()
    assert "do not invent sources" in stage_settings("9")["prompt_overlay"].casefold()
    assert "approve" in stage_settings("8")["prompt_overlay"].casefold()
    for part in ANNOTATION_PARTS:
        assert part in stage_settings("annotated-bibliography")["prompt_overlay"]
    helpers = (REPO / "docs" / "academic-writing-helpers.md").read_text(encoding="utf-8")
    harvard = (REPO / "docs" / "referencing-harvard.md").read_text(encoding="utf-8")
    assert "invent-forbid" not in helpers.casefold()
    assert "invent-forbid" not in harvard.casefold()


def test_word_bytes_omit_house_labels(workspace):
    write_upload(workspace, text=JOURNAL)
    seq = open_sequence()
    row = {
        "id": "src-1",
        "origin": "upload",
        "locator": f"uploads/{ESSAY}/smith.md",
        "author": "Smith, J.",
        "year": "2020",
        "title": "Chokepoints and crude",
        "container": "Maritime Policy",
        "volume": "12",
        "issue": "3",
        "pages": "4-9",
        "doi": "10.1000/strait",
        "quote": "The Strait handles a large share of flows.",
        "annotation": NOTE,
    }
    essay_research_summary(seq, TOPIC, "preview", [row])
    saved = essay_research_summary(
        seq, TOPIC, "save", [row], previewFingerprint=card_digest_for(seq, "essay_research_summary")
    )
    assert saved["stored"] is True
    folder = workspace / "Essay-writer" / ESSAY / "versions" / "1" / "output"
    for name in ("annotation.docx", "download-list.docx"):
        plain = _plain(_zip_text(folder / name))
        assert "invent-forbid" not in plain.casefold(), name
        assert re.search(r"\bdig\b", plain, re.IGNORECASE) is None
    assert "The authors confirm the limit." in _plain(_zip_text(folder / "annotation.docx"))

    write_upload(workspace)
    brief = workspace / "Essay-writer" / ESSAY / "brief.md"
    brief.parent.mkdir(parents=True, exist_ok=True)
    brief.write_text("Genre: report\n", encoding="utf-8")
    seq = open_sequence()
    essay_research_summary(seq, TOPIC, "preview", [marker_source()])
    essay_research_summary(
        seq,
        TOPIC,
        "save",
        [marker_source()],
        previewFingerprint=card_digest_for(seq, "essay_research_summary"),
    )
    essay_pack_validate(seq, marker_pack(), "preview")
    essay_pack_validate(seq, marker_pack(), "save")
    mark_stage7_edited(seq)
    preview = essay_pack_render_word(seq, marker_pack(), "preview", stage="7")
    assert preview["wrote"] is False
    written = essay_pack_render_word(seq, marker_pack(), "save", stage="7")
    assert written["wrote"] is True, written.get("reason")
    folder = workspace / "Essay-writer" / ESSAY / "versions" / "2" / "output"
    essay_xml = _zip_text(folder / f"{seq}.docx")
    plain_essay = _plain(essay_xml)
    assert "grok build" not in plain_essay.casefold()
    assert "invent-forbid" not in essay_xml.casefold()
    assert "not-in-sources" not in essay_xml.casefold()


def test_citation_line_drops_dig_and_keeps_the_academic_verb(tmp_path):
    path = tmp_path / "annotation.docx"
    write_annotation_docx(
        path,
        [
            {
                "parts": [("How firms dig for data. invent-forbid.", False)],
                "paragraph": "The authors confirm the limit. EQR Grok Build Confirm.",
            }
        ],
        empty_note="Nothing to dig here.",
    )
    plain = _plain(_zip_text(path))
    assert not re.search(r"\b(?:dig|EQR|Grok Build|Confirm)\b", plain)
    assert "invent-forbid" not in plain.casefold()
    assert "look-up" in plain
    assert "do not invent sources" in plain
    assert "The authors confirm the limit." in plain
    assert "independent review" in plain
    assert "approve" in plain


def test_annotation_house_label_is_refused_before_word(workspace):
    write_upload(workspace, text=JOURNAL)
    seq = open_sequence()
    row = source()
    row["annotation"] = NOTE + " invent-forbid."
    preview = essay_research_summary(seq, TOPIC, "preview", [row])
    assert preview["ok"] is True
    assert preview.get("refused") != "house-jargon"

    bad = source()
    bad["annotation"] = NOTE + ' "completely fabricated quotation not in file"'
    refused = essay_research_summary(seq, TOPIC, "preview", [bad])
    assert refused["ok"] is False
    assert refused["refused"] == "not-in-sources"
    assert refused["wrote"] is False
    assert not (
        workspace / "Essay-writer" / ESSAY / "versions" / "1" / "output" / "annotation.docx"
    ).exists()


_JARGON = re.compile(
    r"\b(?:doors?|packs?|shelf|seats?|spine|canon|minted?|house|EQR)\b",
    re.IGNORECASE,
)
_TOOL_NAME = re.compile(r"essay\.[a-z]|essay_(?!id\b|writer\b)[a-z]")
_IDENTIFIER = re.compile(r"\b(?:install_grokbuild|pack_id|confirmPhase|cardDigest)\b")


def _person_readable(body: dict) -> list[str]:
    found: list[str] = []
    for key in ("reason", "next"):
        value = body.get(key)
        if isinstance(value, str):
            found.append(value)
    for key in ("blockers", "issues", "notes"):
        items = body.get(key)
        if not isinstance(items, list):
            continue
        for item in items:
            if isinstance(item, dict) and isinstance(item.get("reason"), str):
                found.append(item["reason"])
    return found


def _builder_words(text: str) -> bool:
    return bool(_JARGON.search(text) or _TOOL_NAME.search(text) or _IDENTIFIER.search(text))


def test_chat_keeps_the_tool_id_and_word_does_not():
    spoken = say("Call essay_search after you approve the save.")
    assert "essay_search" in spoken
    assert "essay_id" in say("Check essay_id and essay_writer.")
    assert "essay_writer" in say("Check essay_id and essay_writer.")
    worded = for_word("Call essay_search and legacy essay.search after you approve the save.")
    assert "essay_search" not in worded
    assert "essay." not in worded
    assert "look-up" not in worded
    labeled = strip_word_labels(
        "Call essay_search and legacy essay.search after you approve the save."
    )
    assert "essay_search" not in labeled
    assert "essay." not in labeled
    assert "look-up" not in labeled
    assert "essay_id" in for_word("Keep essay_id and essay_writer.")
    assert "essay_writer" in for_word("Keep essay_id and essay_writer.")
    assert "essay_id" in strip_word_labels("Keep essay_id and essay_writer.")
    assert "essay_writer" in strip_word_labels("Keep essay_id and essay_writer.")
    kept = strip_word_labels("The authors confirm the limit.")
    assert kept == "The authors confirm the limit."
    assert strip_word_labels("the pack size") == "the pack size"
    assert for_word("the pack size") == "the pack size"


def test_malformed_replies_keep_student_words(workspace):
    """A bad draft and a bad source record speak in plain sentences."""
    write_upload(workspace)
    seq = open_sequence()
    draft = essay_pack_validate(seq, "not-a-draft", "preview")
    gathered = essay_research_summary(seq, TOPIC, "preview", sources=["not-a-record"])
    assert draft["reason"] == "The draft was not sent in a form I can read."
    assert gathered["reason"] == "Part of the gathered source was not sent in a form I can read."
    leaks = [
        text
        for reply in (draft, gathered)
        for text in _person_readable(reply)
        if _builder_words(text)
    ]
    assert not leaks, leaks


def _confirmed_sequence(workspace):
    write_upload(workspace)
    seq = open_sequence()
    row = [source()]
    essay_research_summary(seq, TOPIC, "preview", row)
    saved = essay_research_summary(
        seq, TOPIC, "save", row, previewFingerprint=card_digest_for(seq, "essay_research_summary")
    )
    assert saved["stored"] is True
    return seq


def _no_builder_words(body: dict) -> None:
    leaks = [text for text in _person_readable(body) if _builder_words(text)]
    assert not leaks, leaks


def test_formed_view_shape_error_keeps_student_words(workspace):
    seq = _confirmed_sequence(workspace)
    body = pack()
    body["formed_views"] = ["bad"]
    reply = essay_pack_validate(seq, body, "preview")
    assert reply["passed"] is True
    assert not any("formed view" in text.casefold() for text in _person_readable(reply))
    _no_builder_words(reply)


def test_section_shape_error_keeps_student_words(workspace):
    seq = _confirmed_sequence(workspace)
    body = pack()
    body["sections"] = ["bad"]
    reply = essay_pack_validate(seq, body, "preview")
    assert "One section of the draft was not sent in a form I can read." in _person_readable(reply)
    _no_builder_words(reply)


def test_figure_shape_error_keeps_student_words(workspace):
    seq = _confirmed_sequence(workspace)
    body = pack()
    body["figures"] = ["bad"]
    reply = essay_pack_validate(seq, body, "preview")
    assert "One figure in the draft was not sent in a form I can read." in _person_readable(reply)
    _no_builder_words(reply)


def test_claim_shape_error_keeps_student_words():
    issues = check_claims([], ["bad"], {})
    assert [item["reason"] for item in issues] == [
        "Part of the gathered source was not sent in a form I can read."
    ]
    _no_builder_words({"issues": issues})
